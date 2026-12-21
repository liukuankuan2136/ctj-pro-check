"""用受控发布 POM 和实际旧 Java 消费者验收二方库版本。"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from init import commit, git, write
from java_evidence_probe import JavaEvidenceProbe
from verify import Cloud, DEV, REPO, require

RULE = "SS-06-02-02"
MODULE = "app-web"
SUBJECT = MODULE + "/pom.xml"
LIBRARY = MODULE + "/src/main/java/fixture/Library.java"
COORDINATE = "fixture.libs:service"
ENV = "controlled-library-release-ci"
CURRENT_TARGET = COORDINATE + "@1.0.0"
OLD_API = 'package fixture; public class Library { public String greet() { return "v1"; } }\n'
BROKEN_API = OLD_API.replace("greet()", "salute()")
OLD_CONSUMER = """
import fixture.Library;
class Consumer {
    public static void main(String[] args) {
        System.out.println(new Library().greet());
    }
}
"""


def pom(version):
    return f"""<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>fixture.libs</groupId>
  <artifactId>service</artifactId>
  <version>${{revision}}</version>
  <properties><revision>{version}</revision></properties>
</project>
"""


def initialize(repo, version="1.0.1", api=BROKEN_API, base_version="1.0.0"):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, SUBJECT, pom(base_version))
    write(repo, LIBRARY, OLD_API)
    base = commit(repo, "fixed published version and compatible consumer API", 21)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, pom(version) + "<!-- release candidate -->\n")
    write(repo, LIBRARY, api)
    return base, commit(repo, "change registered release candidate", 22)


class ConsumerProbe:
    def __init__(self, repo, base, workspace):
        self.git = repo
        self.workspace = workspace
        self.java = JavaEvidenceProbe()
        self.library(base)
        self.consumer = workspace / "consumer"
        self.consumer.mkdir()
        write(self.consumer, "Consumer.java", OLD_CONSUMER)
        self.compile(self.consumer, "Consumer.java", workspace / base)
        require(self.observe(base) == "PASS", "published consumer must pass")

    def compile(self, build, source, classpath):
        subprocess.run([str(self.java.javac), "--release", "17", "-proc:none", "-classpath", str(classpath),
                        "-d", str(build), str(build / source)], check=True, capture_output=True)

    def library(self, revision):
        output = self.workspace / revision
        if not output.exists():
            output.mkdir()
            write(output, "Library.java", git(self.git, "show", f"{revision}:{LIBRARY}"))
            self.compile(output, "Library.java", output)
        return output

    def observe(self, revision):
        cp = os.pathsep.join((str(self.consumer), str(self.library(revision))))
        result = subprocess.run([str(self.java.java), "-cp", cp, "Consumer"], capture_output=True, text=True)
        if result.returncode == 0 and result.stdout.strip() == "v1":
            return "PASS"
        require("NoSuchMethodError" in result.stderr, result.stderr)
        return "INCOMPATIBLE"


def verify_library_release(app, binding, preview, record_batch, examples=None):
    def bind(target=CURRENT_TARGET):
        return dict(binding(RULE, module=MODULE), parameters={"evidenceSubject": SUBJECT,
                    "evidenceEnvironment": ENV, "evidenceTarget": target})

    def scan(current=app):
        return current.runtime(current.scan())

    def reviewed(run):
        return run["evidenceReviews"][0]

    invalid = preview(app, app.snapshot(), [bind(COORDINATE + "@1.2")])
    require(invalid["conflicts"], invalid)
    previous = app.snapshot()
    trial = preview(app, previous, [bind()])
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 1, trial)
    release = app.publish(previous, [bind()])
    probe = ConsumerProbe(app.repo, app.base, app.directory)

    def report(revision, version, impact):
        ref = "ci://library-compatibility/" + revision
        return {"releaseTarget": CURRENT_TARGET, "jobId": "compile-old-consumer",
                "artifact": ref, "scenario": "run published binary consumer against candidate",
                "inputBoundary": "public consumer method signature", "assertion": "linkage and released behavior",
                "releaseNotesRef": ref + "/notes", "releaseHistoryRef": "artifact://fixture/service/1.0.0/history",
                "previousArtifactRef": "artifact://fixture/service/1.0.0",
                "baseline": {"version": "1.0.0", "matchesPublishedArtifact": True},
                "current": {"version": version, "impactComplete": True, "apiDiffRef": ref + "/api-diff",
                            "impactAssessmentRef": ref + "/impact", "apiImpact": impact, "featureImpact": "MINOR_OR_FIX",
                            "productDirectionChanged": False, "architectureIncompatible": False,
                            "consumerCases": [{"consumerCase": "greet public method", "publishedOutcome": "PASS",
                                               "candidateOutcome": probe.observe(revision), "observationRef": ref + "/java-exit"}]}}

    def submit(revision, material, expected=201, token=None, **override):
        data = {"ruleId": RULE, "ruleVersion": "1.7.0", "headSha": revision, "comparisonBaseSha": app.base,
                "moduleKey": MODULE, "subjectPath": SUBJECT, "environment": ENV, "sourceRef": material["artifact"],
                "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material, **override}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **options)

    observed = report(app.head, "1.0.1", "WIDESPREAD")
    absent = scan()
    require(reviewed(absent)["status"] == "NOT_COVERED" and not absent["newHits"], absent)
    submit(app.head, observed, expected=400, ruleVersion="1.6.0")
    submit(app.head, observed, expected=403, token=DEV)
    mismatched = submit(app.head, dict(observed, current=dict(observed["current"], version="1.0.2")))
    mismatch_run = scan()
    require(reviewed(mismatch_run)["status"] == "NOT_COVERED" and not mismatch_run["newHits"], mismatch_run)
    submitted = submit(app.head, observed)
    first = scan()
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 1
            and reviewed(first)["assessmentFacts"]["expectedSegment"] == "MAJOR", first)
    finding = first["newHits"][0]["findingId"]
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and repeat["newHits"][0]["findingId"] == finding, repeat)

    write(app.repo, SUBJECT, pom("2.0.0"))
    fixed = commit(app.repo, "release incompatible change with major version", 23)
    waiting = scan()
    require(reviewed(waiting)["status"] == "NOT_COVERED" and app.call("/findings/" + finding)["status"] != "RESOLVED", waiting)
    certified = submit(fixed, report(fixed, "2.0.0", "WIDESPREAD"))
    repaired = scan()
    closed = app.call("/findings/" + finding)
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"] and reviewed(repaired)["status"] == "PASS"
            and closed["status"] == "RESOLVED" and closed["resolvedRunId"] == repaired["runId"], (repaired, closed))

    write(app.repo, SUBJECT, pom("1.0.1"))
    write(app.repo, LIBRARY, OLD_API)
    compatible = commit(app.repo, "compatible patch candidate", 24)
    patch = submit(compatible, report(compatible, "1.0.1", "NONE"))
    patch_run = scan()
    require(reviewed(patch_run)["status"] == "PASS" and not patch_run["newHits"], patch_run)

    with TemporaryDirectory(prefix="procheck-library-first-") as directory:
        initial = Cloud(Path(directory), initializer=lambda repo: initialize(repo, "1.0.0.1", OLD_API))
        try:
            initial.start()
            initial.publish(initial.snapshot(), [bind(COORDINATE + "@first")])
            invalid_format = scan(initial)
            require(invalid_format["createdFindingCount"] == 1 and {5, 6} <= {
                e["startLine"] for e in invalid_format["newHits"][0]["evidence"]}, invalid_format)
            initial_id = invalid_format["newHits"][0]["findingId"]
            write(initial.repo, SUBJECT, pom("0.0.1"))
            commit(initial.repo, "retain incorrect initial version", 24)
            wrong_first = scan(initial)
            require(wrong_first["createdFindingCount"] == 0 and wrong_first["newHits"][0]["findingId"] == initial_id, wrong_first)
            write(initial.repo, SUBJECT, pom("1.0.0"))
            commit(initial.repo, "correct initial published version", 25)
            valid_first = scan(initial)
            require(not valid_first["rawHits"] and initial.call("/findings/" + initial_id)["status"] == "RESOLVED", valid_first)
        finally:
            initial.stop()

    with TemporaryDirectory(prefix="procheck-library-stored-version-") as directory:
        existing = Cloud(Path(directory), initializer=lambda repo: initialize(repo, "1.0.0.1", OLD_API, "1.0.0.1"))
        try:
            existing.start()
            existing.publish(existing.snapshot(), [bind()])
            stored = scan(existing)
            require(stored["createdFindingCount"] == 0 and len(stored["rawHits"]) == 1 and not stored["newHits"], stored)
        finally:
            existing.stop()
    record_batch(examples, "rule-executors-55-library-release.json", trial, first, repeat, repaired, [closed],
                 reports=[mismatched, submitted, certified, patch], patchRun=patch_run["runId"],
                 firstReleaseRuns=[invalid_format["runId"], wrong_first["runId"], valid_first["runId"]], storedRun=stored["runId"])
    print(json.dumps({"libraryReleaseRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": 1}))
