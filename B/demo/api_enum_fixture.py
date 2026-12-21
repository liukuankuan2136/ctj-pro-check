"""用真实 Java 序列化和固定 Git 提交验收公开 API 返回枚举。"""

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from init import commit, git, write
from java_evidence_probe import JavaEvidenceProbe
from verify import Cloud, DEV, REPO, require

RULE = "SS-06-02-05"
MODULE = "app-web"
PREFIX = MODULE + "/src/main/java/fixture/"
API = PREFIX + "Library.java"
DTO = PREFIX + "WireResponse.java"
ENUM = PREFIX + "Status.java"
TARGET = "fixture.Library#fetch(fixture.Status)"
ENVIRONMENT = "controlled-java-serialization-ci"
RESPONSE = """package fixture;
import java.io.Serializable;
import java.util.List;

public class WireResponse implements Serializable {
    private static final long serialVersionUID = 1L;
    public WireResponse next;
    public List<String[]> statuses;
}
"""
LIBRARY = """package fixture;

public interface Library {
    WireResponse fetch(Status filter);
    Status direct();
    String parameterOnly(Status filter);
}
"""
STATE = "package fixture; public enum Status { READY }\n"
PRODUCER = """
import fixture.WireResponse;
import fixture.Status;
import java.io.FileOutputStream;
import java.io.ObjectOutputStream;
import java.util.Collections;

class Produce {
    public static void main(String[] arguments) throws Exception {
        var value = new WireResponse();
        value.statuses = Collections.singletonList(VALUE);
        try (var output = new ObjectOutputStream(new FileOutputStream(arguments[0]))) {
            output.writeObject(value);
        }
    }
}
"""
CONSUMER = """
import fixture.WireResponse;
import java.io.FileInputStream;
import java.io.InvalidObjectException;
import java.io.ObjectInputStream;

class Consume {
    public static void main(String[] arguments) throws Exception {
        try (var input = new ObjectInputStream(new FileInputStream(arguments[0]))) {
            var value = (WireResponse) input.readObject();
            String state = value.statuses.get(0)[0];
            System.out.println("ready".equals(state) && value.next == null ? "READ" : "ENUM_VALUE_CHANGED");
        } catch (InvalidObjectException error) {
            if (error.getMessage().contains("enum constant") && error.getMessage().contains("NEW_STATE")) {
                System.out.println("UNKNOWN_ENUM");
                return;
            }
            throw error;
        }
    }
}
"""


def initialize(repo, existing=False):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, API, LIBRARY)
    bad_dto = RESPONSE.replace("List<String[]>", "List<Status[]>")
    bad_enum = STATE.replace("READY", "READY, NEW_STATE")
    write(repo, DTO, bad_dto if existing else RESPONSE)
    write(repo, ENUM, bad_enum if existing else STATE)
    base = commit(repo, "base public API and old consumer contract", 26)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, DTO, bad_dto + "\n")
    write(repo, ENUM, bad_enum)
    return base, commit(repo, "add or retain enum in the return DTO", 27)


class SerializationProbe:
    def __init__(self, app):
        self.app = app
        self.java = JavaEvidenceProbe()
        self.reader = self.compile(app.base, "Consume", CONSUMER)

    def compile(self, revision, main, program):
        root = self.app.directory / (main + "-" + revision)
        if not root.exists():
            root.mkdir()
            for name in (DTO, ENUM):
                write(root, Path(name).name, git(self.app.repo, "show", f"{revision}:{name}"))
            write(root, main + ".java", program)
            result = subprocess.run([str(self.java.javac), "--release", "17", "-proc:none", "-d", str(root),
                                     *(str(path) for path in sorted(root.glob("*.java")))], capture_output=True, text=True)
            require(result.returncode == 0, result.stderr)
        return root

    def observe(self, revision):
        dto = git(self.app.repo, "show", f"{revision}:{DTO}")
        raw = 'new Status[] {Status.NEW_STATE}' if "List<Status[]>" in dto else 'new String[] {"ready"}'
        producer = self.compile(revision, "Produce", PRODUCER.replace("VALUE", raw))
        payload = producer / "wire.bin"
        self.run(producer, "Produce", payload)
        outcome = self.run(self.reader, "Consume", payload)
        require(outcome in {"READ", "UNKNOWN_ENUM"}, outcome)
        return outcome, sha256(payload.read_bytes()).hexdigest()

    def run(self, root, main, payload):
        process = subprocess.run([str(self.java.java), "-cp", os.fspath(root), main, os.fspath(payload)],
                                 capture_output=True, text=True)
        require(process.returncode == 0, process.stderr)
        return process.stdout.strip()


def verify_api_enum(app, binding, preview, record_batch, examples=None):
    def bind(target=TARGET):
        return dict(binding(RULE, module=MODULE), parameters={"evidenceSubject": API,
                    "evidenceEnvironment": ENVIRONMENT, "evidenceTarget": target})

    def scan(current=app):
        return current.runtime(current.scan())

    def review(run):
        return run["evidenceReviews"][0]

    for target, expected in (("fixture.Library#direct()", "HIT"),
                             ("fixture.Library#parameterOnly(fixture.Status)", "PASS")):
        app.publish(app.snapshot(), [bind(target)])
        scoped = scan()
        require(any(row["aspect"] == "source" and row["status"] == expected for row in scoped["coverage"]), scoped["coverage"])
        require(scoped["createdFindingCount"] == 0, scoped["rawHits"])
    bad_preview = preview(app, app.snapshot(), [bind("fixture.Library#fetch(Status filter)")])
    require(bad_preview["conflicts"], bad_preview)
    previous = app.snapshot()
    trial = preview(app, previous, [bind()])
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 1, trial)
    release = app.publish(previous, [bind()])
    probe = SerializationProbe(app)
    baseline, base_digest = probe.observe(app.base)
    require(baseline == "READ", baseline)

    def report(revision):
        actual, digest = probe.observe(revision)
        ref = "ci://api-enum-return/" + revision
        return {"apiMethod": TARGET, "jobId": "old-consumer-wire-probe", "artifact": ref,
                "releasedConsumerRef": "git:" + app.base + "/released-consumer", "baselineProducerRef": "git:" + app.base,
                "candidateProducerRef": "git:" + revision, "codec": "Java ObjectInputStream",
                "responseContractRef": "contract://wire/ready-response", "scenarioCoverageComplete": True,
                "scenario": "read producer response with released classes", "inputBoundary": "new producer state",
                "assertion": "required value and fields preserved", "requiredCases": ["ready-response"],
                "samples": [{"responseCase": "ready-response", "observationRef": ref + "/read",
                             "baselinePayloadRef": "sha256:" + base_digest, "candidatePayloadRef": "sha256:" + digest,
                             "baselineOutcome": baseline, "candidateOutcome": actual}]}

    def submit(revision, material, expected=201, token=None, **override):
        data = {"ruleId": RULE, "ruleVersion": "1.7.0", "headSha": revision, "comparisonBaseSha": app.base,
                "moduleKey": MODULE, "subjectPath": API, "environment": ENVIRONMENT, "sourceRef": material["artifact"],
                "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material, **override}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **options)

    observed = report(app.head)
    require(observed["samples"][0]["candidateOutcome"] == "UNKNOWN_ENUM", observed)
    first = scan()
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 1
            and review(first)["status"] == "NOT_COVERED", first)
    hit = first["newHits"][0]
    finding = hit["findingId"]
    require(hit["details"]["enumReturnPaths"] == ["return.statuses<1>[] → fixture.Status"], hit)
    require({API, DTO, ENUM} <= {evidence["path"] for evidence in hit["evidence"]}, hit)
    submit(app.head, observed, expected=400, ruleVersion="1.6.0")
    submit(app.head, observed, expected=403, token=DEV)
    wrong = submit(app.head, observed, comparisonBaseSha="0" * 40)
    partial = submit(app.head, dict(observed, samples=[], scenarioCoverageComplete=False))
    missing = scan()
    require(review(missing)["status"] == "NOT_COVERED" and wrong["evidenceId"] not in review(missing)["headEvidenceIds"], missing)
    accepted = submit(app.head, observed)
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and len(repeat["rawHits"]) == 1
            and repeat["newHits"][0]["findingId"] == finding and review(repeat)["status"] == "HIT", repeat)

    write(app.repo, DTO, RESPONSE.replace("List<String[]>", "List<ExternalState[]>"))
    commit(app.repo, "temporarily remove return type material", 28)
    uncovered = scan()
    require(uncovered["status"] == "PARTIAL" and app.call("/findings/" + finding)["status"] != "RESOLVED", uncovered)
    write(app.repo, DTO, RESPONSE)
    fixed = commit(app.repo, "return stable response values", 29)
    no_report = scan()
    require(review(no_report)["status"] == "NOT_COVERED" and app.call("/findings/" + finding)["status"] != "RESOLVED", no_report)
    corrected = submit(fixed, report(fixed))
    repaired = scan()
    closed = app.call("/findings/" + finding)
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["rawHits"] and review(repaired)["status"] == "PASS"
            and closed["status"] == "RESOLVED" and closed["resolvedRunId"] == repaired["runId"], (repaired, closed))

    with TemporaryDirectory(prefix="procheck-stored-api-enum-") as directory:
        old = Cloud(Path(directory), initializer=lambda repo: initialize(repo, existing=True))
        try:
            old.start()
            old.publish(old.snapshot(), [bind()])
            stored = scan(old)
            require(len(stored["rawHits"]) == 1 and not stored["newHits"] and stored["createdFindingCount"] == 0, stored)
        finally:
            old.stop()
    record_batch(examples, "rule-executors-56-api-enum-return.json", trial, first, repeat, repaired, [closed],
                 reports=[wrong, partial, accepted, corrected], storedRun=stored["runId"],
                 uncoveredRun=uncovered["runId"], missingRecheckRun=no_report["runId"])
    print(json.dumps({"apiEnumRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": 1}))
