"""验收平台选型的固定有效模型和合成实现的运行指标。"""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from xml.etree import ElementTree

from init import commit, git, write
from maven_reactor_fixture import MavenProbe
from verify import DEV, REPO, require

RULE = "SS-06-02-08"
POM = "pom.xml"
SOURCE = "fixture-input/PlatformProbe.java"
TARGET = "profiles:"
ENVIRONMENT = "controlled-platform-runtime"
ENGINE = "fixture.vendor:engine"
PROBE = """
class PlatformProbe {
    public static void main(String[] arguments) {
        int work = 0;
        for (int request = 0; request < 64; request++) {
            work += STEPS;
        }
        System.out.println(work);
    }
}
"""


def pom(engine=None, existing="1"):
    versions = {"library-api": ("1", "compile"), "existing": (existing, "compile"), "test-implementation": ("1", "test")}
    if engine:
        versions["engine"] = (engine, "runtime")
    dependencies = "\n".join(f"  <dependency><groupId>fixture.vendor</groupId><artifactId>{name}</artifactId>"
                             f"<version>{version}</version><scope>{scope}</scope></dependency>"
                             for name, (version, scope) in versions.items())
    return ("<project><modelVersion>4.0.0</modelVersion><groupId>fixture</groupId><artifactId>platform</artifactId>"
            "<version>1</version><dependencies>\n" + dependencies + "\n</dependencies></project>\n")


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, POM, pom())
    write(repo, SOURCE, PROBE.replace("STEPS", "1"))
    base = commit(repo, "platform with existing artifacts and API dependency", 33)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, POM, pom("1", "2"))
    write(repo, SOURCE, PROBE.replace("STEPS", "3"))
    return base, commit(repo, "evaluate new external platform runtime engine", 34)


def verify_platform_dependency(app, binding, preview, record_batch, examples=None):
    params = {"evidenceSubject": POM, "evidenceTarget": TARGET, "evidenceEnvironment": ENVIRONMENT}
    configured = [dict(binding(RULE, module="root"), parameters=params)]
    previous = app.snapshot()
    trial = preview(app, previous, configured)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 1, trial)
    release = app.publish(previous, configured)
    probe = MavenProbe(app.directory)

    def graph(revision):
        observed = probe.model(app.repo, revision, TARGET)
        declaration = ElementTree.fromstring(git(app.repo, "show", f"{revision}:{POM}"))
        scopes = {f"{dep.findtext('groupId')}:{dep.findtext('artifactId')}": dep.findtext("scope", "compile")
                  for dep in declaration.findall("dependencies/dependency")}
        entries = []
        for item in observed["modules"][0]["directDependencies"]:
            coordinate = item["coordinate"]
            entries.append(dict(item, scope=scopes[coordinate], origin="THIRD_PARTY",
                                kind="API" if coordinate.endswith(":library-api") else "IMPLEMENTATION",
                                evidenceRef=item["declarationRef"], classificationRef="catalog://fixture/" + coordinate))
        return {"effectiveGraphRef": observed["effectiveModelRef"], "activationRef": observed["activationRef"],
                "activeProfileIds": observed["activeProfileIds"], "complete": observed["dependenciesComplete"], "dependencies": entries}

    def work(revision):
        from tempfile import TemporaryDirectory
        import subprocess

        with TemporaryDirectory(prefix="procheck-platform-work-") as directory:
            root = Path(directory)
            write(root, "PlatformProbe.java", git(app.repo, "show", f"{revision}:{SOURCE}"))
            subprocess.run([str(probe.probe.javac), "--release", "17", "-proc:none", "-d", str(root),
                            str(root / "PlatformProbe.java")], check=True, capture_output=True)
            result = subprocess.run([str(probe.probe.java), "-cp", str(root), "PlatformProbe"], check=True, capture_output=True, text=True)
            return int(result.stdout.strip())

    baseline = graph(app.base)
    baseline_work = work(app.base)

    def material(revision, maximum, approved=True):
        current = graph(revision)
        selected = next(item for item in current["dependencies"] if item["coordinate"] == ENGINE)
        ref = f"ci://platform-selection/{revision}"

        def judgement(dimension, status="ACCEPTED"):
            return {"status": status, "evidenceRef": ref + "/" + dimension}

        assessment = {"coordinate": ENGINE, "type": selected["type"], "classifier": selected["classifier"],
                      "version": selected["version"], "reviewRef": ref + "/approval", "selection": judgement("selection"),
                      "alternative": judgement("alternative"), "exitPlan": judgement("exit"),
                      "impact": {"performance": judgement("budget"), "maintenance": judgement("maintenance"),
                                 "compatibility": judgement("compatibility"), "license": judgement("license", "ACCEPTED" if approved else "REJECTED")},
                      "benchmarkNeed": "REQUIRED", "benchmark": {"workloadRef": ref + "/sample-workload", "budgetRef": ref + "/budget",
                                                                  "testRef": ref + "/jvm-probe", "representative": True, "sameConditions": True,
                                                                  "metrics": [{"name": "work", "unit": "steps", "baseline": baseline_work,
                                                                               "current": work(revision), "maximum": maximum}]}}
        return {"platformPom": POM, "platformKind": "FOUNDATION", "platformRegistryRef": "registry://fixture/platform",
                "buildTarget": TARGET, "collectionRef": ref, "baseline": baseline, "current": current, "assessments": [assessment]}

    def submit(revision, observed, expected=201, token=None, **overrides):
        now = datetime.now(timezone.utc)
        data = {"ruleId": RULE, "ruleVersion": "1.7.0", "headSha": revision, "comparisonBaseSha": app.base,
                "moduleKey": "root", "subjectPath": POM, "environment": ENVIRONMENT, "sourceRef": observed["collectionRef"],
                "collectedAt": now.isoformat(), "validUntil": (now + timedelta(hours=2)).isoformat(), "material": observed, **overrides}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **options)

    def scan():
        return app.runtime(app.scan())

    def review(run):
        return run["evidenceReviews"][0]

    failed = material(app.head, maximum=128, approved=False)
    require(failed["assessments"][0]["benchmark"]["metrics"][0]["current"] == 192, failed)
    submit(app.head, failed, expected=400, validUntil=None)
    submit(app.head, failed, expected=400, ruleVersion="0.0.0")
    submit(app.head, failed, token=DEV, expected=403)
    submit(app.head, dict(failed, current=dict(failed["current"], activeProfileIds=["other"])), expected=400)
    outside = submit(app.head, failed, comparisonBaseSha="0" * 40)
    gap = submit(app.head, dict(failed, baseline=dict(baseline, complete=False)))
    no_evidence = scan()
    require(review(no_evidence)["status"] == "NOT_COVERED" and outside["evidenceId"] not in review(no_evidence)["headEvidenceIds"], no_evidence)
    require(gap["status"] == "NOT_COVERED" and not no_evidence["newHits"], gap)
    proved = submit(app.head, failed)
    first = scan()
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 1 and review(first)["status"] == "HIT", first)
    require([item["coordinate"] for item in proved["assessmentFacts"]["introducedImplementations"]] == [ENGINE], proved)
    require("work" in proved["reason"] and "许可证" in proved["reason"], proved)
    finding = first["newHits"][0]["findingId"]
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and repeat["newHits"][0]["findingId"] == finding, repeat)

    write(app.repo, POM, pom("2", "2"))
    write(app.repo, SOURCE, PROBE.replace("STEPS", "2"))
    fixed = commit(app.repo, "select licensed implementation and verify platform budget", 35)
    approved = material(fixed, maximum=128)
    old_selection = submit(fixed, dict(approved, assessments=failed["assessments"]))
    expires = datetime.now(timezone.utc) - timedelta(minutes=1)
    expired = submit(fixed, approved, collectedAt=(expires - timedelta(minutes=5)).isoformat(), validUntil=expires.isoformat())
    pending = scan()
    require(review(pending)["status"] == "NOT_COVERED" and app.call("/findings/" + finding)["status"] != "RESOLVED", pending)
    require(old_selection["status"] == "NOT_COVERED" and expired["status"] == "PASS", (old_selection, expired))
    accepted = submit(fixed, approved)
    repaired = scan()
    closed = app.call("/findings/" + finding)
    require(repaired["snapshotId"] == release["snapshotId"] and not repaired["newHits"] and review(repaired)["status"] == "PASS"
            and closed["status"] == "RESOLVED" and closed["resolvedRunId"] == repaired["runId"], (repaired, closed))
    record_batch(examples, "rule-executors-58-platform-dependency.json", trial, first, repeat, repaired, [closed],
                 reports=[outside, gap, proved, old_selection, expired, accepted], missingRecheckRun=pending["runId"])
    print(json.dumps({"platformDependencyRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": 1}))
