"""验收构造器、同名方法组及类内方法排列。"""

import json

from init import commit, git, write
from songshan_fixture import JAVA
from verify import REPO, require

OVERLOAD = "SS-01-04-20"
ORDER = "SS-01-04-21"
OLD = JAVA + "OldMethodOrder.java"
NEW = JAVA + "NewMethodOrder.java"
GOOD = JAVA + "GoodMethodOrder.java"


def source(name):
    return f"""package example;
class {name} {{
    private String value;
    {name}() {{}}
    public void refresh() {{}}
    {name}(String value) {{ this.value = value; }}
    public void write(int value) {{}}
    public void load() {{}}
    public void write(String value) {{}}
    public String getValue() {{ return value; }}
    private void helper() {{}}
}}
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    old = source("OldMethodOrder")
    write(repo, OLD, old)
    base = commit(repo, "baseline method ordering", 34)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + old)
    write(repo, NEW, source("NewMethodOrder"))
    write(repo, GOOD, """package example;
class GoodMethodOrder {
    private String value;
    public Object getOrder() { return new Object(); }
    protected void process() {}
    private void process(int count) {}
    void packageHook() {}
    private void prepare() {}
    public String getValue() { return value; }
    public void setValue(String value) { this.value = value; }
}
""")
    return base, commit(repo, "add interrupted overload and accessor order", 35)


def method_order_rules(app, binding, preview, record_batch, examples=None):
    initial = app.snapshot()
    rules = (OVERLOAD, ORDER)
    bindings = [binding(rule) for rule in rules]
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == len(rules), trial)
    release = app.publish(initial, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 3
            and all(hit["subjectPath"] == NEW for hit in fresh), {"coverage": first["coverage"], "hits": fresh})
    for rule, lines in ((OVERLOAD, [6, 9]), (ORDER, [11])):
        require(sorted(hit["evidence"][0]["startLine"] for hit in fresh if hit["ruleId"] == rule) == lines, fresh)
    require(all(len(hit["evidence"]) == 2 for hit in fresh), fresh)
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 3, first["rawHits"])
    require({row["ruleId"] for row in first["coverage"] if row["path"] == GOOD and row["status"] == "PASS"}
            == set(rules), first["coverage"])
    rescan = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    ids = {hit["findingId"] for hit in fresh}
    require(rescan["createdFindingCount"] == 0 and {hit["findingId"] for hit in rescan["newHits"]} == ids, rescan)

    fixed = """package example;
class NewMethodOrder {
    private String value;
    NewMethodOrder() {}
    NewMethodOrder(String value) { this.value = value; }
    public void refresh() {}
    public void write(int value) {}
    @Deprecated
    public void write(String value) {}
    public void load() {}
    private void helper() {}
    public String getValue() { return value; }
}
"""
    write(app.repo, NEW, fixed)
    commit(app.repo, "group overloads and move property readers", 36)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and len(repaired["rawHits"]) == 3, repaired)
    findings = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == repaired["runId"]
                        for row in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-21-method-order.json", trial, first, rescan, repaired, findings)
    print(json.dumps({"methodOrderRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": rescan["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": repaired["headSha"],
                      "resolvedFindings": sorted(ids)}))
