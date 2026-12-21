"""验证 MySQL 代表查询的索引排序、实际回表和复合索引取舍。"""

from datetime import datetime, timedelta, timezone
import json

from init import commit, write
from mysql_plan_evidence_fixture import initialize, MODULE, SUBJECT
from verify import REPO, require

SORT, COVER, COMPOSITE = ("SS-05-02-05", "SS-05-02-06", "SS-05-02-09")
RULES = (SORT, COVER, COMPOSITE)


def verify_index_evidence(app, binding, preview, record_batch, examples=None):
    environment = "controlled-mysql-index"
    target = "order-index-review"
    bindings = [dict(binding(rule, module=MODULE), parameters={"evidenceSubject": SUBJECT,
                     "evidenceEnvironment": environment, "evidenceTarget": target}) for rule in RULES]
    previous = app.snapshot()
    trial = preview(app, previous, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 3, trial)
    release = app.publish(previous, bindings)
    now = datetime.now(timezone.utc)
    common = {"mysqlVersion": "8.0.36", "databaseScope": target, "queryRef": "git:order-query.sql",
              "parameterSampleRef": "archive://mysql-index/order-parameters", "planRef": "archive://mysql-index/plan",
              "targetPlanCaptured": True, "effectiveIndexRef": "catalog://orders/index/buyer-and-time"}
    order = [{"column": "buyer_name", "direction": "ASC"}, {"column": "created_at", "direction": "DESC"}]
    sort_ok = dict(common, orderAnalysisComplete=True, predicateRef="git:query-predicates", queryOrder=order,
                   extraSort=False, indexOrderObserved=True, effectiveIndexOrder=order)
    cover_ok = dict(common, representativeHotPath=True, coverageObservationComplete=True,
                    projectionRef="git:order-query/projection", filterColumnsRef="git:order-query/filter",
                    indexCostRef="analysis://covering-index/storage", coveringAccess=True, baseTableLookups=0)
    composite_ok = dict(common, compositeStudyComplete=True,
                        predicateDistributionRef="archive://mysql-index/order-predicates",
                        selectivityRef="archive://mysql-index/selectivity", sampleRows=200,
                        orderedColumns=[{"column": "buyer_name", "distinctValues": 180},
                                        {"column": "active", "distinctValues": 2}])
    baseline = dict(zip(RULES, (sort_ok, cover_ok, composite_ok)))
    broken = {SORT: dict(sort_ok, extraSort=True, rowsSorted=3500, approvedSmallSort=False),
              COVER: dict(cover_ok, coveringAccess=False, baseTableLookups=50),
              COMPOSITE: dict(composite_ok, orderedColumns=composite_ok["orderedColumns"][::-1],
                              approvedOrderTradeoff=False)}
    insufficient = {SORT: dict(sort_ok, effectiveIndexOrder=order[::-1]),
                    COVER: dict(cover_ok, baseTableLookups=50),
                    COMPOSITE: dict(composite_ok, sampleRows=0)}

    def submit(rule, material, revision=None, expected=201, **changes):
        data = {"ruleId": rule, "ruleVersion": "1.7.0", "headSha": revision or app.head, "moduleKey": MODULE,
                "subjectPath": SUBJECT, "environment": environment, "sourceRef": "archive://mysql-index/" + rule,
                "collectedAt": (now - timedelta(minutes=1)).isoformat(),
                "validUntil": (now + timedelta(hours=1)).isoformat(), "material": material, **changes}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data)

    def statuses(run):
        return {row["ruleId"]: row["status"] for row in run["evidenceReviews"]}

    missing = app.runtime(app.scan())
    require(statuses(missing) == dict.fromkeys(RULES, "NOT_COVERED"), missing["evidenceReviews"])
    for rule in RULES:
        submit(rule, baseline[rule], expected=400, ruleVersion="1.6.0")
    uncertain = [submit(rule, insufficient[rule]) for rule in RULES]
    require(all(report["status"] == "NOT_COVERED" for report in uncertain), uncertain)
    exploratory = [
        submit(SORT, dict(broken[SORT], approvedSmallSort=True, rowsSorted=8,
                         approvedRowsLimit=100, sortApprovalRef="approval://mysql/small-bytes"), environment="sandbox-report"),
        submit(COMPOSITE, dict(broken[COMPOSITE], approvedOrderTradeoff=True,
                              comparisonPlanRef="archive://mysql-index/compared",
                              orderDecisionRef="approval://mysql/leading-equality"), environment="sandbox-report"),
    ]
    require(all(report["status"] == "PASS" for report in exploratory), exploratory)
    outside_approval = submit(SORT, dict(broken[SORT], approvedSmallSort=True, approvedRowsLimit=100,
                                        sortApprovalRef="approval://mysql/small-bytes"), environment="sandbox-report")
    require(outside_approval["status"] == "HIT", outside_approval)
    originals = [submit(rule, baseline[rule], app.base) for rule in RULES]
    reports = [submit(rule, broken[rule]) for rule in RULES]
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 3
            and statuses(first) == dict.fromkeys(RULES, "HIT"), first["evidenceReviews"])
    require({item["ruleId"] for item in first["newHits"]} == set(RULES), first["newHits"])
    ids = {item["findingId"] for item in first["newHits"]}
    repeated = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeated["createdFindingCount"] == 0 and {item["findingId"] for item in repeated["newHits"]} == ids,
            repeated["newHits"])
    write(app.repo, SUBJECT, "SELECT buyer_name, created_at FROM order_record WHERE region_code = ? "
                             "ORDER BY buyer_name ASC, created_at DESC;\n")
    fixed = commit(app.repo, "select only covered columns in indexed order", 58)
    without = app.runtime(app.scan())
    require(statuses(without) == dict.fromkeys(RULES, "NOT_COVERED")
            and all(app.call("/findings/" + item)["status"] != "RESOLVED" for item in ids), without["evidenceReviews"])
    accepted = [submit(rule, baseline[rule], fixed) for rule in RULES]
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and statuses(repaired) == dict.fromkeys(RULES, "PASS"), repaired["evidenceReviews"])
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-28-mysql-index-evidence.json", trial, first, repeated, repaired, findings,
                 reports=[*uncertain, *exploratory, outside_approval, *originals, *reports, *accepted],
                 missingRecheck={k: without[k] for k in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"mysqlIndexRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": repeated["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": fixed,
                      "resolvedFindings": sorted(ids)}))
