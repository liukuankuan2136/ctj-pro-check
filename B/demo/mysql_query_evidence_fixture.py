"""用受控报告验收 MySQL 的 NULL 聚合与分页查询证据。"""

from datetime import datetime, timezone
import json

from init import commit, git, write
from verify import DEV, REPO, require

DISTINCT, SUM, PAGE = ("SS-05-03-02", "SS-05-03-03", "SS-05-03-05")
RULES = (DISTINCT, SUM, PAGE)
MODULE = "ledger-mybatis"
SUBJECT = MODULE + "/queries/report.sql"
GOOD = """SELECT COUNT(*) FROM (SELECT DISTINCT region, code FROM order_report) AS groups_counted;
SELECT SUM(amount) FROM order_report WHERE region = ?;
-- application checks the count before requesting a page
SELECT COUNT(*) FROM order_report WHERE region = ?;
SELECT id FROM order_report WHERE region = ? ORDER BY id LIMIT ?;
"""
BAD = GOOD.replace("COUNT(*) FROM (SELECT DISTINCT region, code FROM order_report) AS groups_counted",
                   "COUNT(DISTINCT region, code) FROM order_report").replace(
                       "-- application checks the count before requesting a page",
                       "-- regression: application skips null and zero-count guards")


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, SUBJECT, GOOD)
    base = commit(repo, "baseline guarded mysql query contracts", 59)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, BAD)
    return base, commit(repo, "regress jdbc aggregate and pagination behavior", 60)


def verify_query_evidence(app, binding, preview, record_batch, examples=None):
    environment, target = "controlled-mysql-tests", "order-report-contracts"
    bindings = [dict(binding(rule, module=MODULE), parameters={"evidenceSubject": SUBJECT,
                     "evidenceEnvironment": environment, "evidenceTarget": target}) for rule in RULES]
    previous = app.snapshot()
    trial = preview(app, previous, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 3, trial)
    release = app.publish(previous, bindings)
    common = {"testCase": target, "mysqlVersion": "8.0.36", "jobId": "mysql-ci-23",
              "artifact": "ci://mysql-ci-23/report", "dataFixtureRef": "git:queries/order-report-fixture",
              "executedInTargetMysql": True, "scenario": "order-report", "inputBoundary": "NULL, duplicate and empty",
              "assertion": "SQL and application contracts"}
    single = {"caseKey": "single", "columnCount": 1, "tuples": [["a"], ["a"], [None]],
              "observedSqlCount": 1, "observedBusinessCount": 2}
    composite = {"caseKey": "multi", "columnCount": 2,
                 "tuples": [["a", "01"], ["a", "01"], [None, "01"], [None, None]],
                 "observedSqlCount": 1, "observedBusinessCount": 3}
    distinct_ok = dict(common, canonicalValueRef="ci://mysql-ci-23/canonical-test-tuples",
                       nullTuplePolicy="INCLUDE_NULL_TUPLES", samples=[single, composite])
    empty = {"caseKey": "no-rows", "selectedRows": 0, "nonNullValues": 0, "observedSqlSum": None,
             "mappedOutcome": "RETURNED", "mappedValue": "0", "mappingTraceRef": "ci://mysql-ci-23/mapper"}
    all_null = dict(empty, caseKey="all-null", selectedRows=2)
    values = dict(empty, caseKey="non-null", selectedRows=3, nonNullValues=2, observedSqlSum="15.10", mappedValue="15.1")
    sum_ok = dict(common, nullAggregatePolicy="MAP_TO_ZERO", samples=[empty, all_null, values])
    zero = {"caseKey": "zero", "observedCount": 0, "returnedItems": 0, "returnedCollection": True,
            "pageSize": 10, "pageOffset": 0, "statements": ["COUNT"], "queryTraceRef": "ci://mysql-ci-23/query/zero"}
    nonzero = dict(zero, caseKey="nonzero", observedCount=12, returnedItems=10, statements=["COUNT", "PAGE"])
    page_ok = dict(common, completeQueryTrace=True, samples=[zero, nonzero])
    valid = dict(zip(RULES, (distinct_ok, sum_ok, page_ok)))
    violation = {DISTINCT: dict(distinct_ok, samples=[single, dict(composite, observedBusinessCount=1)]),
                 SUM: dict(sum_ok, samples=[dict(empty, mappedOutcome="NULL_UNBOX"), all_null, values]),
                 PAGE: dict(page_ok, samples=[dict(zero, statements=["COUNT", "PAGE"]), nonzero])}
    gaps = {DISTINCT: dict(distinct_ok, samples=[single]), SUM: dict(sum_ok, samples=[empty, values]),
            PAGE: dict(page_ok, completeQueryTrace=False)}

    def submit(rule, material, revision=None, expected=201, token=None, **changes):
        data = {"ruleId": rule, "ruleVersion": "1.7.0", "headSha": revision or app.head, "moduleKey": MODULE,
                "subjectPath": SUBJECT, "environment": environment, "sourceRef": "ci://mysql-ci-23/" + rule,
                "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material, **changes}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **options)

    def statuses(run):
        return {review["ruleId"]: review["status"] for review in run["evidenceReviews"]}

    for rule in RULES:
        submit(rule, valid[rule], expected=400, ruleVersion="1.6.0")
        submit(rule, valid[rule], expected=403, token=DEV)
    missing = [submit(rule, gaps[rule]) for rule in RULES]
    without = app.runtime(app.scan())
    require(statuses(without) == dict.fromkeys(RULES, "NOT_COVERED"), without["evidenceReviews"])
    original = [submit(rule, valid[rule], app.base) for rule in RULES]
    reports = [submit(rule, violation[rule]) for rule in RULES]
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 3
            and statuses(first) == dict.fromkeys(RULES, "HIT"), first["evidenceReviews"])
    ids = {item["findingId"] for item in first["newHits"]}
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and {item["findingId"] for item in repeat["newHits"]} == ids, repeat)
    write(app.repo, SUBJECT, GOOD + "-- rechecked fixed aggregate and paging guards\n")
    fixed = commit(app.repo, "restore mysql null and zero guards", 61)
    uncovered = app.runtime(app.scan())
    require(statuses(uncovered) == dict.fromkeys(RULES, "NOT_COVERED")
            and all(app.call("/findings/" + item)["status"] != "RESOLVED" for item in ids), uncovered["evidenceReviews"])
    accepted = [submit(rule, valid[rule], fixed) for rule in RULES]
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and statuses(repaired) == dict.fromkeys(RULES, "PASS"), repaired["evidenceReviews"])
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-29-mysql-query-evidence.json", trial, first, repeat, repaired, findings,
                 reports=[*missing, *original, *reports, *accepted],
                 missingRecheck={k: uncovered[k] for k in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"mysqlQueryEvidenceRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": repeat["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": fixed,
                      "resolvedFindings": sorted(ids)}))
