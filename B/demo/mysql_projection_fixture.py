"""固定 SQL 与 Mapper XML 的通配投影验收。"""

import json
from datetime import datetime, timezone

from init import commit, git, write
from verify import REPO, require

RULE, MAPPING = ("SS-05-04-01", "SS-05-04-03")
MODULE = "ledger-mybatis"
PATH = MODULE + "/queries/"
OLD, NEW, XML, GOOD, DYNAMIC, IBATIS = (PATH + name for name in
                                      ("legacy.sql", "orders.sql", "OrderMapper.xml", "report.sql",
                                       "DynamicMapper.xml", "LegacyOrder.xml"))


def mapper(projection, explicit=True):
    result = 'resultMap="order"' if explicit else 'resultType="demo.Order"'
    return f"""<?xml version="1.0" encoding="utf-8"?>
<mapper namespace="demo.OrderMapper">
  <select
      id="lookup" {result}>
    SELECT {projection} FROM order_header WHERE customer = #{{customerId}}
  </select>
  <resultMap id="order" type="demo.Order"><id property="id" column="id"/></resultMap>
  <select id="count" resultType="long">SELECT COUNT(*) FROM order_header</select>
</mapper>
"""


def ibatis(projection, explicit=True):
    result = 'resultMap="row"' if explicit else 'resultClass="demo.Order"'
    return f"""<sqlMap namespace="legacyOrders">
  <resultMap id="row" class="demo.Order"><result property="id" column="id"/></resultMap>
  <select id="list" {result}>SELECT {projection} FROM order_header</select>
</sqlMap>
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, OLD, "SELECT customer.* FROM customer;\n")
    write(repo, NEW, "SELECT DISTINCT o.id FROM order_header AS o;\n")
    write(repo, XML, mapper("id"))
    write(repo, IBATIS, ibatis("id"))
    base = commit(repo, "baseline explicit mapper projections and legacy wildcard", 77)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\nSELECT customer.* FROM customer;\n")
    write(repo, NEW, "SELECT DISTINCT o.* FROM order_header AS o;\n")
    write(repo, XML, mapper("*", explicit=False))
    write(repo, IBATIS, ibatis("id", explicit=False))
    write(repo, GOOD, """-- SELECT * in a comment is not returned.
SELECT COUNT(*), id * amount, (SELECT COUNT(*) FROM order_header) AS total FROM order_header;
""")
    write(repo, DYNAMIC, """<mapper namespace="demo.DynamicMapper">
  <select id="partial">SELECT <include refid="columns" /> FROM order_header</select>
</mapper>
""")
    return base, commit(repo, "add wildcard projections in SQL and XML", 78)


def verify_projection(app, binding, preview, record_batch, examples=None):
    previous = app.snapshot()
    environment, target = "controlled-mapper-review", "order-result"
    bindings = [binding(RULE, module=MODULE), dict(binding(MAPPING, module=MODULE),
                parameters={"entityResultTypes": ["demo.Order"], "evidenceSubject": XML,
                            "evidenceTarget": target, "evidenceEnvironment": environment})]
    trial = preview(app, previous, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(previous, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 4
            and {(hit["ruleId"], hit["subjectPath"], hit["evidence"][0]["startLine"]) for hit in fresh}
            == {(RULE, NEW, 1), (RULE, XML, 5), (MAPPING, XML, 4), (MAPPING, IBATIS, 3)}, fresh)
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 1, first["rawHits"])
    coverage = {(row["path"], row["status"]) for row in first["coverage"]}
    require({(GOOD, "PASS"), (DYNAMIC, "NOT_COVERED")} <= coverage, coverage)
    require(first["evidenceReviews"][0]["status"] == "NOT_COVERED", first["evidenceReviews"])
    ids = {hit["findingId"] for hit in fresh}
    again = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(again["createdFindingCount"] == 0 and {hit["findingId"] for hit in again["newHits"]} == ids, again)
    write(app.repo, NEW, "SELECT ${columns} FROM order_header AS o;\n")
    write(app.repo, XML, """<mapper namespace="demo.OrderMapper">
  <select id="lookup">SELECT <include refid="columns" /> FROM order_header</select>
</mapper>
""")
    commit(app.repo, "replace the fixed queries with unresolved projections", 79)
    gap = app.runtime(app.scan())
    require({(NEW, "NOT_COVERED"), (XML, "NOT_COVERED")} <=
            {(row["path"], row["status"]) for row in gap["coverage"]}
            and all(app.call("/findings/" + item)["status"] != "RESOLVED" for item in ids), gap["coverage"])
    write(app.repo, NEW, "SELECT DISTINCT o.id, o.created_at FROM order_header AS o;\n")
    write(app.repo, XML, mapper("id, created_at"))
    write(app.repo, IBATIS, ibatis("id, created_at"))
    fixed = commit(app.repo, "select explicit columns in both query sources", 80)
    material = {"reviewScope": target, "reviewRef": "review://mapper/order",
                "observations": [
                    {"criterionId": "projection-map", "decision": "SATISFIED",
                     "reference": "review://mapper/order/projection", "observedFact": "订单查询通过显式结果映射提供所需属性。"},
                    {"criterionId": "table-coverage", "decision": "SATISFIED",
                     "reference": "review://mapper/order/table-inventory", "observedFact": "已核对订单表和计数查询的返回约定。"},
                ]}
    request = {"ruleId": MAPPING, "ruleVersion": "1.7.0", "headSha": fixed, "moduleKey": MODULE,
               "subjectPath": XML, "environment": environment, "sourceRef": "review://mapper/order",
               "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material}
    app.call(REPO + "/evidence", method="POST", expected=400, data=dict(request, ruleVersion="1.6.0"))
    accepted = app.call(REPO + "/evidence", method="POST", expected=201, data=request)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and repaired["evidenceReviews"][0]["status"] == "PASS", repaired)
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-35-mysql-projection.json", trial, first, again, repaired, findings, reports=[accepted],
                 incompleteRecheck={key: gap[key] for key in ("runId", "headSha", "coverage")})
    print(json.dumps({"mysqlProjectionRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": again["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": fixed,
                      "resolvedFindings": sorted(ids)}))
