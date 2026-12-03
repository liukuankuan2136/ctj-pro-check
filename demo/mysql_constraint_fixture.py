"""验证 MySQL 版本字表与外键治理。"""

from datetime import datetime, timezone
import json

from init import commit, git, write
from verify import REPO, require

RESERVED, FOREIGN = ("SS-05-01-04", "SS-05-03-06")
MODULE = "ledger-mybatis"
PATH = MODULE + "/schema/"
OLD, NEW, GOOD = (PATH + name for name in ("old.sql", "new.sql", "approved.sql"))
BAD = """CREATE TABLE order_item (
  id BIGINT,
  `range` INT,
  supplier_id BIGINT,
  CONSTRAINT fk_supplier FOREIGN KEY (supplier_id) REFERENCES supplier(id) ON DELETE CASCADE
);
"""
FIXED = """CREATE TABLE order_item (
  id BIGINT,
  range_start INT,
  supplier_id BIGINT
);
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, OLD, BAD)
    write(repo, NEW, FIXED)
    base = commit(repo, "baseline mysql naming and data relations", 54)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + BAD)
    write(repo, NEW, BAD)
    write(repo, GOOD, """CREATE TABLE partner.shipment (
    id BIGINT,
    supplier_id BIGINT,
    payload VARCHAR(4) COMMENT 'A literal containing range is accepted'
);
ALTER TABLE partner.shipment ADD CONSTRAINT fk_vendor
    FOREIGN KEY (supplier_id) REFERENCES partner.supplier (id) ON UPDATE RESTRICT;
""")
    return base, commit(repo, "add reserved names and business foreign keys", 55)


def verify_constraints(app, binding, preview, record_batch, examples=None):
    starting = app.snapshot()
    no_version = app.publish(starting, [binding(RESERVED, module=MODULE)])
    unknown = app.runtime(app.scan())
    require(unknown["snapshotId"] == no_version["snapshotId"] and not unknown["newHits"]
            and any(row["ruleId"] == RESERVED and row["path"] == NEW and row["status"] == "NOT_COVERED"
                    for row in unknown["coverage"]), unknown["coverage"])
    version, source = "8.0.36", "fixture://mysql-8.0.36/minimal-reserved-words"
    environment, target = "controlled-ddl-review", "order-relations"
    bindings = [dict(binding(RESERVED, module=MODULE), parameters={"mysqlKeywordVersion": version,
                     "mysqlKeywordSource": source, "mysqlReservedWords": ["RANGE", "DESC"]}),
                dict(binding(FOREIGN, module=MODULE), parameters={"externalSchemaTables": ["partner.shipment"],
                     "evidenceSubject": NEW, "evidenceEnvironment": environment, "evidenceTarget": target})]
    current = app.snapshot()
    trial = preview(app, current, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(current, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 2
            and {(hit["ruleId"], hit["subjectPath"]) for hit in fresh} == {(RESERVED, NEW), (FOREIGN, NEW)}, fresh)
    reserved, foreign = (next(hit for hit in fresh if hit["ruleId"] == rule) for rule in (RESERVED, FOREIGN))
    require(reserved["evidence"][0]["startLine"] == 3 and reserved["details"]["keywordSource"] == source, reserved)
    require(foreign["evidence"][0]["startLine"] == 5 and foreign["details"]["actions"] == ["DELETE CASCADE"], foreign)
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 2, first["rawHits"])
    require({row["ruleId"] for row in first["coverage"] if row["path"] == GOOD and row["status"] == "PASS"}
            == {RESERVED, FOREIGN}, first["coverage"])
    ids = {hit["findingId"] for hit in fresh}
    again = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(again["createdFindingCount"] == 0 and {hit["findingId"] for hit in again["newHits"]} == ids, again)
    write(app.repo, NEW, "CREATE TABLE order_item LIKE external_schema.external_order;\n")
    commit(app.repo, "temporarily reference an incomplete table declaration", 56)
    incomplete = app.runtime(app.scan())
    require({row["ruleId"] for row in incomplete["coverage"] if row["path"] == NEW and row["status"] == "NOT_COVERED"}
            == {RESERVED, FOREIGN}, incomplete["coverage"])
    require(all(app.call("/findings/" + item)["status"] != "RESOLVED" for item in ids), incomplete["runId"])

    write(app.repo, NEW, FIXED)
    repaired_sha = commit(app.repo, "rename the column and remove the business foreign key", 57)
    body = {"ruleId": FOREIGN, "ruleVersion": "1.7.0", "headSha": repaired_sha, "moduleKey": MODULE,
            "subjectPath": NEW, "environment": environment, "sourceRef": "review://order-relations",
            "collectedAt": datetime.now(timezone.utc).isoformat(),
            "material": {"reviewScope": target, "reviewRef": "review://order-relations",
                         "observations": [
                             {"criterionId": "relation-ownership", "decision": "SATISFIED",
                              "reference": "review://order/service-ownership",
                              "observedFact": "订单服务维护供应商引用并在删除前核对活跃引用。"},
                             {"criterionId": "constraint-exceptions", "decision": "APPROVED_EXCEPTION",
                              "reference": "review://order/supplier-migration",
                              "observedFact": "仅合作方外部模式保留原有引用约束。",
                              "approvalRef": "approval://external/partner-shipment"},
                         ]}}
    app.call(REPO + "/evidence", method="POST", expected=400, data=dict(body, ruleVersion="1.6.0"))
    accepted = app.call(REPO + "/evidence", method="POST", expected=201, data=body)
    require(accepted["status"] == "PASS", accepted)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and repaired["evidenceReviews"][0]["status"] == "PASS", repaired)
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-27-mysql-constraints.json", trial, first, again, repaired, findings,
                 reports=[accepted], missingDictionary={k: unknown[k] for k in ("runId", "snapshotId", "coverage")},
                 incompleteRecheck={k: incomplete[k] for k in ("runId", "headSha", "coverage")})
    print(json.dumps({"mysqlConstraintsRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": again["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": repaired_sha,
                      "resolvedFindings": sorted(ids)}))
