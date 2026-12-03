"""并行验收项目空 catch 与非空 catch 人工评审。"""

import json
from datetime import datetime, timezone

from init import commit, git, write
from java_evidence_probe import JavaEvidenceProbe
from songshan_error_review import CATCH_HANDLING_CHECKLIST
from verify import DEV, REPO, require

RULE = "SS-02-02-04"
EMPTY_RULE = "CR-08.java-empty-catch"
SRC = "app-web/src/main/java/example/"
SUBJECT = SRC + "Handlers.java"
PROBE = SRC + "FailureProbe.java"
TARGET = "example/Handlers/save(boolean):catch:IllegalStateException:1"
ENVIRONMENT = "controlled-handler-review"
GOOD = """package example;
class Handlers {
    boolean save(boolean admitted) {
        try {
            if (!admitted) {
                throw new IllegalStateException("declined");
            }
            return true;
        } catch (IllegalStateException failure) {
            return false;
        }
    }
    void audit(boolean ready) {
        try {
            if (!ready) {
                throw new IllegalStateException("unavailable");
            }
        } catch (IllegalStateException failure) {
            throw failure;
        }
    }
}
"""
BAD = GOOD.replace("            return false;", '            System.err.println("declined");\n            return true;')
BAD = BAD.replace("            throw failure;", "            ; // 尚未处理")
HARNESS = """package example;
public class FailureProbe {
    public static void main(String[] args) {
        System.out.println(new Handlers().save(false) ? "accepted" : "rejected");
    }
}
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, SUBJECT, GOOD)
    write(repo, PROBE, HARNESS)
    base = commit(repo, "baseline exception handling", 20)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, BAD)
    return base, commit(repo, "conceal a rejection and add an empty handler", 21)


def review_parameters(subject=SUBJECT, target=TARGET):
    return {"evidenceSubject": subject, "evidenceEnvironment": ENVIRONMENT, "evidenceTarget": target}


def submit(app, revision, artifact, observations, expected=201, token=None, subject=SUBJECT, target=TARGET, **overrides):
    data = {"ruleId": RULE, "ruleVersion": "1.7.0", "headSha": revision, "moduleKey": "app-web",
            "subjectPath": subject, "environment": ENVIRONMENT, "sourceRef": artifact,
            "collectedAt": datetime.now(timezone.utc).isoformat(),
            "material": {"reviewScope": target, "reviewRef": artifact, "observations": observations}, **overrides}
    options = {} if token is None else {"token": token}
    return app.call(REPO + "/evidence", method="POST", data=data, expected=expected, **options)


def verify_catches(app, binding, preview, record_batch, examples=None):
    initial = app.snapshot()
    bindings = [{**binding(EMPTY_RULE), "ruleVersion": "1"},
                dict(binding(RULE), parameters=review_parameters())]
    planned = preview(app, initial, bindings)
    require(not planned["conflicts"] and planned["triggerableRuleCount"] == 2, planned)
    release = app.publish(initial, bindings)
    probe = JavaEvidenceProbe()

    def observe(revision):
        result, = probe.observe(app.repo, revision, (SUBJECT, PROBE), "example.FailureProbe")
        artifact = "review://handler-probe/" + revision
        observations = []
        for criterion in CATCH_HANDLING_CHECKLIST:
            cid = criterion["criterionId"]
            info = "只读样例，没有事务或持久化操作。" if cid == "transaction-outcome" else f"失败输入返回 {result}。"
            observations.append({"criterionId": cid, "observedFact": info,
                                 "decision": "SATISFIED" if result == "rejected" or cid == "transaction-outcome" else "VIOLATED",
                                 "reference": artifact + "#" + cid})
        return artifact, observations

    original = submit(app, app.base, *observe(app.base))
    observed = observe(app.head)
    submit(app, app.head, *observed, token=DEV, expected=403)
    submit(app, app.head, *observed, expected=400, ruleVersion="1.6.0")
    failed = submit(app, app.head, *observed)
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 2, first)
    hits = {hit["ruleId"]: hit for hit in first["newHits"]}
    require(hits[EMPTY_RULE]["subjectPath"] == SUBJECT and hits[RULE]["evidence"][0]["symbol"] == TARGET
            and hits[RULE]["evidence"][0]["startLine"] == 9, hits)
    require(hits[EMPTY_RULE]["relatedRules"][0]["ruleId"] == RULE and hits[RULE]["details"]["evidenceIds"] == [failed["evidenceId"]], hits)
    ids = {hit["findingId"] for hit in hits.values()}
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and {hit["findingId"] for hit in repeat["newHits"]} == ids, repeat)
    write(app.repo, SUBJECT, BAD.replace('System.err.println("declined");\n            return true;', "return false;"))
    commit(app.repo, "return rejection pending current review", 22)
    unavailable = app.runtime(app.scan())
    require(unavailable["evidenceReviews"][0]["status"] == "NOT_COVERED"
            and app.call("/findings/" + hits[RULE]["findingId"])["status"] != "RESOLVED", unavailable["coverage"])
    write(app.repo, SUBJECT, GOOD + "\n// 修复空处理块后提交复验证据。\n")
    fixed = commit(app.repo, "restore both exception handlers", 23)
    accepted = submit(app, fixed, *observe(fixed))
    repaired = app.runtime(app.scan())
    require(not repaired["newHits"] and repaired["evidenceReviews"][0]["status"] == "PASS", repaired)
    findings = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(row["resolvedRunId"] == repaired["runId"] and row["status"] == "RESOLVED" for row in findings), findings)
    record_batch(examples, "rule-executors-51-catch-handling.json", planned, first, repeat, repaired, findings,
                 evidenceReports=[original, failed, accepted],
                 missingRecheck={key: unavailable[key] for key in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"catchReviewRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": 2}))
