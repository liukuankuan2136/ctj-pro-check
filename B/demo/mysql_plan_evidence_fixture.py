"""固定提交上的 MySQL 表规模、前缀和计划证据验收。"""

from datetime import datetime, timedelta, timezone
import json

from init import commit, git, write
from verify import DEV, REPO, require

SCALE, PREFIX, ACCESS_LEVEL = ("SS-05-01-14", "SS-05-02-03", "SS-05-02-08")
RULES = (SCALE, PREFIX, ACCESS_LEVEL)
MODULE = "ledger-mybatis"
SUBJECT = MODULE + "/metrics/order-query.sql"


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, SUBJECT, "SELECT id FROM order_record WHERE region_code = ?;\n")
    base = commit(repo, "baseline representative order query", 43)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, "SELECT id FROM order_record WHERE region_code = ? ORDER BY buyer_name;\n")
    return base, commit(repo, "revise indexed query and table statistics scope", 44)


def evidence(app, binding, preview, record_batch, examples=None):
    environment = "controlled-mysql-plan"
    target = "orders-query"
    bindings = [dict(binding(rule, module=MODULE), parameters={"evidenceSubject": SUBJECT,
                     "evidenceEnvironment": environment, "evidenceTarget": target}) for rule in RULES]
    initial = app.snapshot()
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 3, trial)
    release = app.publish(initial, bindings)
    now = datetime.now(timezone.utc)
    stamp = (now - timedelta(minutes=30)).isoformat()
    expiry = (now + timedelta(hours=1)).isoformat()
    shared = {"databaseScope": target, "mysqlVersion": "8.0.36"}
    scale = dict(shared, targetTableMeasured=True, statisticsRef="archive://mysql/table-statistics",
                 measuredAt=stamp, sizeMeasurementBasis="目标物理表数据和索引字节",
                 rowCountBasis="受控环境精准计数", rowCount=5_000_000, tableBytes=2_000_000_000)
    prefix = dict(shared, targetIndexObserved=True, indexMetadataRef="archive://mysql/indexes", columnType="VARCHAR",
                  columnLength=100, prefixLength=12, prefixStudyComplete=True,
                  selectivityRef="archive://mysql/prefix-study", targetPolicyRef="policy://mysql/prefix-coverage",
                  sampleRows=1000, distinctFullValues=400, distinctPrefixValues=396,
                  minimumSelectivityBasisPoints=9900, requiredQueriesCovered=True)
    table = {"queryBlock": "select-1", "table": "order_record", "tableRows": 5_000_000,
             "interpretationRef": "analysis://mysql/access/order", "accessType": "range"}
    access = dict(shared, queryRef="git:order-query.sql", parameterSampleRef="archive://mysql/parameters",
                  planRef="archive://mysql/explain", targetPlanCaptured=True, completePlan=True, tableAccesses=[table])
    baseline = dict(zip(RULES, (scale, prefix, access)))
    broken = {SCALE: dict(scale, rowCount=5_000_001),
              PREFIX: dict(prefix, prefixLength=None),
              ACCESS_LEVEL: dict(access, tableAccesses=[dict(table, accessType="ALL")])}
    ambiguous = {SCALE: dict(scale, targetTableMeasured=False), PREFIX: dict(prefix, prefixStudyComplete=False),
                 ACCESS_LEVEL: dict(access, tableAccesses=[dict(table, accessType="index_merge")])}

    def submit(rule, material, revision=None, expected=201, token=None, **changes):
        body = {"ruleId": rule, "ruleVersion": "1.7.0", "moduleKey": MODULE, "headSha": revision or app.head,
                "subjectPath": SUBJECT, "environment": environment, "sourceRef": "archive://mysql/fixture/" + rule,
                "collectedAt": stamp, "validUntil": expiry, "material": material, **changes}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=body, **options)

    def decisions(run):
        return {row["ruleId"]: row["status"] for row in run["evidenceReviews"]}

    missing = app.runtime(app.scan())
    require(decisions(missing) == dict.fromkeys(RULES, "NOT_COVERED"), missing["coverage"])
    for rule in RULES:
        submit(rule, baseline[rule], expected=400, ruleVersion="1.6.0")
        submit(rule, baseline[rule], expected=403, token=DEV)
    variant_materials = [(SCALE, dict(scale, tableBytes=2_000_000_001), "HIT"),
                         (PREFIX, dict(prefix, distinctPrefixValues=395), "HIT"),
                         (ACCESS_LEVEL, dict(access, tableAccesses=[dict(table, accessType="const")]), "PASS")]
    variants = []
    for rule, material, expected in variant_materials:
        variant = submit(rule, material, environment="unbound-environment")
        require(variant["status"] == expected, variant)
        variants.append(variant)
    require(app.runtime(app.scan())["runId"] == missing["runId"], "其他环境证据不能影响当前运行")
    insufficient = [submit(rule, ambiguous[rule]) for rule in RULES]
    uncertain = app.runtime(app.scan())
    require(decisions(uncertain) == dict.fromkeys(RULES, "NOT_COVERED") and not uncertain["newHits"], uncertain["coverage"])
    originals = [submit(rule, baseline[rule], app.base) for rule in RULES]
    failures = [submit(rule, broken[rule]) for rule in RULES]
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 3
            and decisions(first) == dict.fromkeys(RULES, "HIT"), first)
    ids = {hit["findingId"] for hit in first["newHits"]}
    require({hit["ruleId"] for hit in first["newHits"]} == set(RULES), first["newHits"])
    rescan = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(rescan["createdFindingCount"] == 0 and {hit["findingId"] for hit in rescan["newHits"]} == ids, rescan)
    write(app.repo, SUBJECT, "SELECT id FROM order_recent WHERE region_code = ? AND active = 1;\n")
    fixed = commit(app.repo, "address table scale and index access", 45)
    missing_recheck = app.runtime(app.scan())
    require(decisions(missing_recheck) == dict.fromkeys(RULES, "NOT_COVERED")
            and all(app.call("/findings/" + item)["status"] != "RESOLVED" for item in ids), missing_recheck["coverage"])
    final_access = dict(access, tableAccesses=[dict(table, table="order_recent", accessType="ref")])
    accepted = [submit(SCALE, scale, fixed), submit(PREFIX, prefix, fixed), submit(ACCESS_LEVEL, final_access, fixed)]
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and repaired["status"] == "COMPLETE"
            and decisions(repaired) == dict.fromkeys(RULES, "PASS"), repaired["coverage"])
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == repaired["runId"]
                        for row in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-24-mysql-plan-evidence.json", trial, first, rescan, repaired, findings,
                 reports=[*variants, *insufficient, *originals, *failures, *accepted],
                 missingRecheckRun={k: missing_recheck[k] for k in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"mysqlPlanRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": rescan["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": repaired["headSha"],
                      "resolvedFindings": sorted(ids)}))
