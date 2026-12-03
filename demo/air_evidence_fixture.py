"""使用单次扫描中的三个分项结果验收 AIR 汇总。"""

from datetime import datetime, timedelta, timezone
import hashlib
import json

from init import commit, git, write
from java_evidence_probe import JavaEvidenceProbe
import test_automation_fixture as automatic
from verify import REPO, require

AGGREGATE = "SS-03-01-01"
INDEPENDENT = "SS-03-01-03"
REPEATABLE = "SS-03-01-04"
COMPONENTS = (automatic.RULE, INDEPENDENT, REPEATABLE)
WRONG = automatic.GOOD.replace(
    "assertThrows(IllegalArgumentException.class, () -> { throw new IllegalArgumentException(); });",
    "System.out.println(2 + 2);")
HARNESS = """package example;
import org.junit.jupiter.api.Assertions;
public class AutomationProbe {
    public static void main(String[] args) {
        var method = new AutomationTest();
        if (args[0].equals("suite")) {
            new AutomationTest().readsInput();
        }
        int checks = Assertions.automatic;
        int exceptions = Assertions.exception;
        method.exercise();
        System.out.println((Assertions.automatic - checks) + "|" + (Assertions.exception - exceptions));
        if (args[0].equals("random-order")) {
            new AutomationTest().readsInput();
        }
    }
}
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, automatic.TEST, automatic.ANNOTATION)
    write(repo, automatic.ASSERTIONS, automatic.FRAMEWORK)
    write(repo, automatic.PROBE, HARNESS)
    write(repo, automatic.SUBJECT, automatic.GOOD + "}\n")
    base = commit(repo, "baseline AIR probe", 17)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, automatic.SUBJECT, WRONG + "}\n")
    return base, commit(repo, "AIR probe requires manual verification", 18)


def verify_air(app, binding, preview, record_batch, examples=None):
    scope = {"evidenceSubject": automatic.SUBJECT, "evidenceEnvironment": "air-demo-jvm",
             "evidenceTarget": automatic.TARGET}
    bindings = [dict(binding(rule), parameters=scope) for rule in (AGGREGATE, *COMPONENTS)]
    initial = app.snapshot()
    planned = preview(app, initial, bindings)
    require(not planned["conflicts"] and planned["triggerableRuleCount"] == 4, planned)
    release = app.publish(initial, bindings)
    probe = JavaEvidenceProbe()

    def material(revision):
        sources = (automatic.TEST, automatic.ASSERTIONS, automatic.SUBJECT, automatic.PROBE)

        def run(mode):
            return probe.observe(app.repo, revision, sources, "example.AutomationProbe", mode)

        isolated = run("single")
        repeated = run("single")
        suite = run("suite")
        random = run("random-order")
        checks, exceptions = map(int, isolated[-1].split("|"))
        artifact = "ci://air-fixture/" + revision
        common = {"testCase": automatic.TARGET, "scenario": "fixed sample", "inputBoundary": "unchanged harness",
                  "assertion": "automatic result from exercise", "jobId": revision[:12], "artifact": artifact,
                  "frameworkVersion": "synthetic-junit-adapter-1"}
        input_digest = hashlib.sha256(b"single").hexdigest()
        return {
            automatic.RULE: dict(common, executions=[
                {"traceRef": artifact + "/isolated", "outcome": "EXECUTED", "interactionTraceComplete": True,
                 "assertionTraceComplete": True, "requiresInteractiveInput": False,
                 "requiresManualOutputCheck": len(isolated) > 1 and checks + exceptions == 0,
                 "automaticAssertions": checks, "frameworkExceptionAssertions": exceptions}]),
            INDEPENDENT: dict(common, isolatedPassed=True, randomizedPassed=random == isolated, suitePassed=suite == isolated),
            REPEATABLE: dict(common, isolationManifestRef=artifact + "/harness", executions=[
                {"jobId": f"{revision[:12]}-{index}", "artifact": f"{artifact}/isolated-{index}", "isolated": True,
                 "controlledInputSha256": input_digest, "outcome": "PASSED",
                 "assertionResultSha256": hashlib.sha256(json.dumps(output).encode()).hexdigest()}
                for index, output in enumerate([isolated, repeated])]),
        }

    def submit(rule, evidence, revision, expected=201, **overrides):
        data = {"ruleId": rule, "ruleVersion": "1.7.0", "headSha": revision, "moduleKey": "app-web",
                "subjectPath": automatic.SUBJECT, "environment": scope["evidenceEnvironment"],
                "sourceRef": evidence["artifact"], "collectedAt": datetime.now(timezone.utc).isoformat(),
                "material": evidence, **overrides}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data)

    def aggregate(run):
        reviews = [row for row in run["evidenceReviews"] if row["ruleId"] == AGGREGATE]
        require(len(reviews) == 1, run["evidenceReviews"])
        return reviews[0]

    original = material(app.base)
    introduced = material(app.head)
    baseline = [submit(rule, original[rule], app.base) for rule in COMPONENTS]
    require(all(row["status"] == "PASS" for row in baseline), baseline)
    submit(AGGREGATE, introduced[automatic.RULE], app.head, expected=400)
    submit(REPEATABLE, introduced[REPEATABLE], app.head, expected=400, ruleVersion="1.6.0")
    wrong_env = submit(INDEPENDENT, introduced[INDEPENDENT], app.head, environment="another-jvm")
    now = datetime.now(timezone.utc)
    expired = submit(REPEATABLE, introduced[REPEATABLE], app.head,
                     collectedAt=(now - timedelta(days=2)).isoformat(),
                     validUntil=(now - timedelta(days=1)).isoformat())
    automation_failure = submit(automatic.RULE, introduced[automatic.RULE], app.head)
    first = app.runtime(app.scan())
    partial = aggregate(first)
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 1, first)
    require(partial["status"] == "NOT_COVERED" and partial["coveredComponents"] == 1
            and partial["violatingComponents"] == 1 and wrong_env["evidenceId"] not in partial["headEvidenceIds"]
            and expired["evidenceId"] in partial["headEvidenceIds"], partial)
    require(first["newHits"][0]["ruleId"] == automatic.RULE, first["newHits"])
    finding = first["newHits"][0]["findingId"]
    accepted = [submit(rule, introduced[rule], app.head) for rule in (INDEPENDENT, REPEATABLE)]
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    complete = aggregate(repeat)
    require(complete["status"] == "HIT" and complete["coveredComponents"] == 3
            and [row["status"] for row in complete["components"]] == ["HIT", "PASS", "PASS"], complete)
    require(repeat["createdFindingCount"] == 0 and [item["findingId"] for item in repeat["newHits"]] == [finding]
            and all(hit["ruleId"] != AGGREGATE for hit in repeat["rawHits"]), repeat)

    write(app.repo, automatic.SUBJECT, automatic.GOOD + "}\n\n")
    fixed = commit(app.repo, "restore automatic assertion and run all AIR checks", 19)
    unavailable = app.runtime(app.scan())
    require(aggregate(unavailable)["status"] == "NOT_COVERED" and not aggregate(unavailable)["headEvidenceIds"]
            and app.call("/findings/" + finding)["status"] != "RESOLVED", unavailable["coverage"])
    observed = material(fixed)
    fresh = [submit(rule, observed[rule], fixed) for rule in COMPONENTS]
    repaired = app.runtime(app.scan())
    verified = aggregate(repaired)
    require(verified["status"] == "PASS" and verified["coveredComponents"] == 3
            and set(verified["headEvidenceIds"]) == {report["evidenceId"] for report in fresh}, verified)
    closed = app.call("/findings/" + finding)
    require(closed["status"] == "RESOLVED" and closed["resolvedRunId"] == repaired["runId"], closed)
    record_batch(examples, "rule-executors-50-air-rollup.json", planned, first, repeat, repaired, [closed],
                 evidenceReports=[*baseline, wrong_env, expired, automation_failure, *accepted, *fresh],
                 missingRecheck={key: unavailable[key] for key in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"airRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": 1}))
