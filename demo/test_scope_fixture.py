"""验证测试归属与核心增量同提交 CI 结果。"""

from datetime import datetime, timezone
import json

from init import commit, git, write
from verify import DEV, REPO, require

CORE, DIRECTORY = ("SS-03-01-06", "SS-03-01-07")
MODULE = "app-web"
MAIN = MODULE + "/src/main/java/product/"
TEST = MODULE + "/src/test/java/product/"
CUSTOM = MODULE + "/quality/sources"
SUBJECT = MAIN + "Order.java"
OLD, NEW, SAME_NAME, WILDCARD = (MAIN + file for file in
                               ("OldTest.java", "NewTest.java", "Example.java", "Wildcard.java"))


def test_source(name):
    return f"""package product;
import org.junit.jupiter.params.ParameterizedTest;
public class {name} {{
    @ParameterizedTest void testOrder(String value) {{ }}
}}
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, SUBJECT, "package product; class Order { int minimum() { return 1; } }\n")
    write(repo, OLD, test_source("OldTest"))
    base = commit(repo, "baseline core order and existing misplaced test", 50)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, "package product; class Order { int minimum() { return 2; } }\n")
    write(repo, OLD, "\n" + test_source("OldTest"))
    write(repo, NEW, test_source("NewTest"))
    write(repo, TEST + "Approved.java", test_source("Approved"))
    write(repo, CUSTOM + "/product/Custom.java", test_source("Custom"))
    write(repo, SAME_NAME, "package product; class Example { @interface Test {} @Test void document() {} }\n")
    write(repo, WILDCARD, "package product; import org.junit.jupiter.api.*; class Wildcard { @Test void test() {} }\n")
    return base, commit(repo, "change core order contract and add test declarations", 51)


def verify_scope(app, binding, preview, record_batch, examples=None):
    previous = app.snapshot()
    environment = "controlled-ci"
    target = "core-order-cases"
    bindings = [dict(binding(CORE), parameters={"evidenceSubject": SUBJECT,
                     "evidenceEnvironment": environment, "evidenceTarget": target}),
                dict(binding(DIRECTORY), parameters={"approvedTestSourcePaths": [CUSTOM]})]
    trial = preview(app, previous, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(previous, bindings)

    order_min = {"caseKey": "order-min", "jobId": "unit-11", "artifact": "ci://unit-11/junit.xml", "outcome": "PASSED"}
    zero_order = dict(order_min, caseKey="zero-order")
    unrelated = dict(order_min, caseKey="unrelated-case", outcome="ASSERTION_FAILURE")
    material = {"testCase": target, "scenario": "核心订单规则", "inputBoundary": "最小数量和零数量",
                "assertion": "最小请求行为及非法数量的异常", "coreRegistryRef": "policy://core-modules/orders",
                "changeMapRef": "ci://unit-11/commit-to-cases.json", "executionManifestRef": "ci://unit-11/manifest.json",
                "coverageMappingComplete": True,
                "coreChanges": [{"changeKey": "order-guard", "mappingRef": "ci://unit-11/mapping/order-guard",
                                 "requiredCases": [{"caseKey": "order-min"}, {"caseKey": "zero-order"}]}]}

    def submit(executions, expected=201, token=None, **changes):
        body = {"ruleId": CORE, "ruleVersion": "1.7.0", "headSha": app.head, "comparisonBaseSha": app.base,
                "moduleKey": MODULE, "subjectPath": SUBJECT, "environment": environment,
                "sourceRef": "ci://unit-11/core-increment", "collectedAt": datetime.now(timezone.utc).isoformat(),
                "material": dict(material, executions=executions), **changes}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=body, **options)

    submit([order_min, zero_order], expected=400, ruleVersion="1.6.0")
    submit([order_min, zero_order], expected=403, token=DEV)
    stale = submit([order_min, zero_order], comparisonBaseSha=app.head)
    require(stale["status"] == "PASS", stale)
    missing = submit([order_min])
    require(missing["status"] == "NOT_COVERED", missing)
    failure = submit([order_min, dict(zero_order, outcome="ASSERTION_FAILURE")])
    require(failure["status"] == "HIT", failure)

    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 2
            and {(hit["ruleId"], hit["subjectPath"]) for hit in fresh} == {(CORE, SUBJECT), (DIRECTORY, NEW)}, fresh)
    require(first["evidenceReviews"][0]["comparisonBaseSha"] == app.base
            and stale["evidenceId"] not in first["evidenceReviews"][0]["headEvidenceIds"], first["evidenceReviews"])
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 1, first["rawHits"])
    coverage = {(row["ruleId"], row["path"]): row["status"] for row in first["coverage"]}
    require(coverage[DIRECTORY, WILDCARD] == "NOT_COVERED"
            and all(coverage[DIRECTORY, path] == "PASS" for path in
                    (SAME_NAME, TEST + "Approved.java", CUSTOM + "/product/Custom.java")), first["coverage"])
    ids = {hit["findingId"] for hit in fresh}
    core_id = next(hit["findingId"] for hit in fresh if hit["ruleId"] == CORE)
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and {hit["findingId"] for hit in repeat["newHits"]} == ids, repeat)
    write(app.repo, SUBJECT, "package product; class Order { int minimum() { return 3; } }\n")
    commit(app.repo, "fix core behavior before collecting a new CI report", 52)
    uncovered = app.runtime(app.scan())
    require(uncovered["evidenceReviews"][0]["status"] == "NOT_COVERED"
            and app.call("/findings/" + core_id)["status"] != "RESOLVED", uncovered["evidenceReviews"])
    git(app.repo, "mv", NEW, TEST + "NewTest.java")
    fixed = commit(app.repo, "move the unit test to the test source root", 53)
    accepted = submit([order_min, zero_order, unrelated], headSha=fixed)
    require(accepted["status"] == "PASS", accepted)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and repaired["evidenceReviews"][0]["status"] == "PASS", repaired)
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-26-test-scope.json", trial, first, repeat, repaired, findings,
                 reports=[stale, missing, failure, accepted],
                 missingRecheck={k: uncovered[k] for k in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"testScopeRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedFindings": sorted(ids)}))
