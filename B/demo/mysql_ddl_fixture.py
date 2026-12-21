"""以固定 MySQL DDL 和审核记录验收结构检测。"""

from datetime import datetime, timezone
import json

from init import commit, git, write
from verify import REPO, require

NAMES, INDEXES, VARCHAR = ("SS-05-01-02", "SS-05-01-05", "SS-05-01-08")
MODULE = "ledger-mybatis"
SQL = MODULE + "/src/main/resources/"
OLD, NEW, GOOD, UNKNOWN = (SQL + name for name in ("old.sql", "new.sql", "good.sql", "unknown.sql"))
BAD = """CREATE DATABASE TestSchema;
CREATE TABLE `2order` (
  id BIGINT,
  `order_12_item` INT,
  code VARCHAR(5001),
  PRIMARY KEY (id),
  UNIQUE KEY idx_code (code),
  KEY idx_id_code (id, code)
);
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, OLD, BAD)
    write(repo, NEW, "CREATE TABLE order_item (id BIGINT, code VARCHAR(5000));\n")
    base = commit(repo, "baseline mysql structural declarations", 37)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + BAD)
    write(repo, NEW, BAD)
    write(repo, GOOD, """# CREATE TABLE RawName would be a comment.
CREATE DATABASE order_archive;
CREATE TABLE order_archive.order_item (
    id BIGINT,
    item2 VARCHAR(5000) COMMENT 'a semicolon; and parentheses () here',
    PRIMARY KEY (id)
);
ALTER TABLE order_archive.order_item ADD COLUMN external_code VARCHAR(100);
CREATE UNIQUE INDEX uk_item2 ON order_archive.order_item (item2);
CREATE INDEX idx_external_code ON order_archive.order_item (external_code(10) DESC);
""")
    write(repo, UNKNOWN, "CREATE TABLE copied LIKE order_item;\n")
    return base, commit(repo, "introduce mysql structural changes", 38)


def ddl_rules(app, binding, preview, record_batch, examples=None):
    previous = app.snapshot()
    environment = "mysql-structural-review"
    target = "varchar-storage"
    bindings = [binding(NAMES, module=MODULE),
                dict(binding(INDEXES, module=MODULE), parameters={"compositeIndexNaming": "FIELDS_IN_ORDER"}),
                dict(binding(VARCHAR, module=MODULE), parameters={"evidenceSubject": NEW,
                     "evidenceEnvironment": environment, "evidenceTarget": target})]
    trial = preview(app, previous, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 3, trial)
    release = app.publish(previous, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 5
            and all(hit["subjectPath"] == NEW for hit in fresh), {"coverage": first["coverage"], "hits": fresh})
    for rule, lines in ((NAMES, [1, 2, 4]), (INDEXES, [7]), (VARCHAR, [5])):
        require(sorted(hit["evidence"][0]["startLine"] for hit in fresh if hit["ruleId"] == rule) == lines, fresh)
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 5, first["rawHits"])
    for path, status in ((GOOD, "PASS"), (UNKNOWN, "NOT_COVERED")):
        require({row["ruleId"] for row in first["coverage"] if row["path"] == path and row["status"] == status}
                == {NAMES, INDEXES, VARCHAR}, first["coverage"])
    require(first["evidenceReviews"][0]["status"] == "NOT_COVERED", first["evidenceReviews"])
    rescan = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    ids = {hit["findingId"] for hit in fresh}
    require(rescan["createdFindingCount"] == 0 and {hit["findingId"] for hit in rescan["newHits"]} == ids, rescan)

    write(app.repo, NEW, "CREATE TABLE order_item LIKE external_schema.order_item;\n")
    commit(app.repo, "run recheck against incomplete table context", 39)
    uncovered = app.runtime(app.scan())
    require({row["ruleId"] for row in uncovered["coverage"] if row["path"] == NEW and row["status"] == "NOT_COVERED"}
            == {NAMES, INDEXES, VARCHAR}, uncovered["coverage"])
    require(all(app.call("/findings/" + item)["status"] != "RESOLVED" for item in ids), uncovered["runId"])
    fixed = (BAD.replace("TestSchema", "order_archive").replace("`2order`", "order_item")
             .replace("`order_12_item`", "order_item12").replace("5001", "5000")
             .replace("UNIQUE KEY idx_code", "UNIQUE KEY uk_code"))
    write(app.repo, NEW, fixed)
    repaired_sha = commit(app.repo, "fix mysql declaration names and capacity", 40)
    material = {"reviewScope": target, "reviewRef": "review://fixture/varchar",
                "observations": [
                    {"criterionId": "data-and-access-shape", "decision": "SATISFIED",
                     "reference": "archive://fixture/length-distribution",
                     "observedFact": "按实际长度和访问索引确认声明上限为 5000。"},
                    {"criterionId": "storage-layout", "decision": "SATISFIED", "reference": "review://fixture/storage",
                     "observedFact": "已核对可接受输入边界，不需要新增 TEXT 或附表。"},
                ]}
    request = {"ruleId": VARCHAR, "ruleVersion": "1.7.0", "moduleKey": MODULE, "headSha": repaired_sha,
               "subjectPath": NEW, "environment": environment, "sourceRef": "review://fixture/varchar",
               "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material}
    app.call(REPO + "/evidence", method="POST", data=dict(request, ruleVersion="1.6.0"), expected=400)
    accepted = app.call(REPO + "/evidence", method="POST", data=request, expected=201)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and len(repaired["rawHits"]) == 5 and repaired["evidenceReviews"][0]["status"] == "PASS", repaired)
    findings = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == repaired["runId"]
                        for row in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-22-mysql-ddl.json", trial, first, rescan, repaired, findings, reports=[accepted],
                 incompleteRecheck={k: uncovered[k] for k in ("runId", "headSha", "status", "coverage")})
    print(json.dumps({"mysqlDdlRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": rescan["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": repaired["headSha"],
                      "resolvedFindings": sorted(ids)}))
