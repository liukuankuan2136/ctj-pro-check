"""验收 Java 声明名的语法检查及命名用词评审。"""

from datetime import datetime, timezone
import json

from init import commit, git, write
from songshan_fixture import JAVA
from verify import REPO, require

ENDS = "SS-01-01-01"
WORDING = "SS-01-01-02"
NEW = JAVA + "NewIdentifier.java"
OLD = JAVA + "OldIdentifier.java"
GOOD = JAVA + "GoodIdentifier.java"
BAD = """package example._group;
class BadName$ {
    int _field;
    void bad$(int $argument) {
        int 数量 = $argument;
    }
}
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    old = """package example;
class $OldName {
    int old$;
    void earlier(int 次数) {}
}
"""
    write(repo, OLD, old)
    write(repo, NEW, "package example; class NewIdentifier {}\n")
    base = commit(repo, "baseline Java identifier checks", 31)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + old)
    write(repo, NEW, BAD)
    write(repo, GOOD, """package example;
class GoodIdentifier {
    int visible$middle;
    String words = "测试用户 _value$";
    // 变量名说明。
    void listOrders() {}
}
""")
    return base, commit(repo, "add noncompliant Java identifiers", 32)


def checklists(app, binding, preview, record_batch, examples=None):
    original = app.snapshot()
    environment = "controlled-vocabulary"
    target = "identifier-policy"
    bindings = [binding(ENDS), dict(binding(WORDING), parameters={"evidenceSubject": NEW,
                      "evidenceEnvironment": environment, "evidenceTarget": target})]
    trial = preview(app, original, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(original, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 6
            and all(hit["subjectPath"] == NEW for hit in fresh), {"coverage": first["coverage"], "hits": fresh})
    require(sorted(hit["evidence"][0]["startLine"] for hit in fresh if hit["ruleId"] == ENDS)
            == [1, 2, 3, 4, 4], fresh)
    require([hit["evidence"][0]["startLine"] for hit in fresh if hit["ruleId"] == WORDING] == [5], fresh)
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 3, first["rawHits"])
    require({row["ruleId"] for row in first["coverage"] if row["path"] == GOOD and row["status"] == "PASS"}
            == {ENDS, WORDING}, first["coverage"])
    require(first["evidenceReviews"][0]["status"] == "NOT_COVERED"
            and not first["evidenceReviews"][0]["headEvidenceIds"], first["evidenceReviews"])
    identities = {hit["findingId"] for hit in fresh}
    rescan = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(rescan["createdFindingCount"] == 0 and {hit["findingId"] for hit in rescan["newHits"]} == identities, rescan)

    fixed_source = (BAD.replace("example._group", "example.group").replace("BadName$", "GoodName")
                    .replace("_field", "field").replace("bad$", "read")
                    .replace("$argument", "amount").replace("数量", "quantity"))
    write(app.repo, NEW, fixed_source)
    fixed = commit(app.repo, "correct Java identifier names", 33)
    material = {
        "reviewScope": target,
        "reviewRef": "review://fixture/terminology",
        "observations": [
            {"criterionId": "mixed-language", "decision": "SATISFIED",
             "reference": "review://fixture/names", "observedFact": "quantity 和 amount 用英文表达业务含义。"},
            {"criterionId": "approved-terms", "decision": "SATISFIED",
             "reference": "dictionary://fixture", "observedFact": "当前变更没有依赖未登记的专名。"},
        ],
    }
    request = {"ruleId": WORDING, "ruleVersion": "1.7.0", "moduleKey": "app-web", "headSha": fixed,
               "subjectPath": NEW, "environment": environment, "sourceRef": "review://fixture/identifier",
               "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material}
    app.call(REPO + "/evidence", method="POST", data=dict(request, ruleVersion="1.6.0"), expected=400)
    approved = app.call(REPO + "/evidence", method="POST", data=request, expected=201)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and len(repaired["rawHits"]) == 3 and repaired["evidenceReviews"][0]["status"] == "PASS",
            repaired)
    findings = [app.call("/findings/" + finding) for finding in sorted(identities)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == repaired["runId"]
                        for row in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-20-java-identifiers.json", trial, first, rescan, repaired, findings, reports=[approved])
    print(json.dumps({"identifierRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": rescan["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": repaired["headSha"],
                      "resolvedFindings": sorted(identities)}))
