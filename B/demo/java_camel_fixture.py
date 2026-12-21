"""验收小驼峰命名、真实覆写契约和存量声明的稳定身份。"""

import json

from init import commit, git, write
from songshan_fixture import JAVA
from verify import REPO, require

RULE = "SS-01-01-05"
OLD = JAVA + "OldCamel.java"
NEW = JAVA + "NewCamel.java"
GOOD = JAVA + "GoodCamel.java"
UNKNOWN = JAVA + "UnknownCamel.java"
PARENT = JAVA + "CompatibilityParent.java"
BAD = """    int bad_field;
    static final int LEGACY_CONSTANT = 12;
    enum State { STARTED }
    int read_value(int user_id) {
        int LocalValue = user_id;
        java.util.function.IntUnaryOperator operation = arg_value -> arg_value + LocalValue;
        return operation.applyAsInt(1);
    }
    int read_value(long userId) {
        return (int) userId;
    }
"""


def source(name, body, parent=""):
    return "package example;\nclass " + name + parent + " {\n" + body + "}\n"


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, PARENT, source("CompatibilityParent", "    public void legacy_name() {}\n"))
    old = source("OldCamel", BAD)
    write(repo, OLD, old)
    base = commit(repo, "baseline Java camel-case problems", 37)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + old)
    write(repo, NEW, source("NewCamel", BAD))
    write(repo, GOOD, source("GoodCamel", """    int _edge;
    int 数量;
    @Override
    public void legacy_name() {}
    GoodCamel(int inputV2) {
        int localValue = inputV2;
    }
""", " extends CompatibilityParent"))
    write(repo, UNKNOWN, source("UnknownCamel", "    public void legacy_name() {}\n", " extends MissingParent"))
    return base, commit(repo, "add Java lower-camel naming issues", 38)


def verify_camel(app, binding, preview, record_batch, examples=None):
    previous = app.snapshot()
    bindings = [binding(RULE)]
    trial = preview(app, previous, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 1, trial)
    release = app.publish(previous, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 6
            and all(hit["subjectPath"] == NEW for hit in fresh),
            {"coverage": first["coverage"], "hits": fresh})
    require(sorted(hit["evidence"][0]["startLine"] for hit in fresh) == [3, 6, 6, 7, 8, 11], fresh)
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 6, first["rawHits"])
    for path, status in ((GOOD, "PASS"), (UNKNOWN, "NOT_COVERED")):
        require(any(row["path"] == path and row["ruleId"] == RULE and row["status"] == status
                    for row in first["coverage"]), first["coverage"])
    overloads = [hit["identity"] for hit in fresh if "名称 read_value " in hit["description"]]
    require(len(overloads) == len(set(overloads)) == 2, fresh)
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    ids = {hit["findingId"] for hit in fresh}
    require(repeat["createdFindingCount"] == 0 and {hit["findingId"] for hit in repeat["newHits"]} == ids, repeat)
    repaired_source = (BAD.replace("bad_field", "badField").replace("read_value", "readValue")
                       .replace("user_id", "userId").replace("LocalValue", "localValue").replace("arg_value", "argValue"))
    write(app.repo, NEW, source("NewCamel", repaired_source))
    fixed = commit(app.repo, "repair Java lower-camel names", 39)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and len(repaired["rawHits"]) == 6, repaired)
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-43-java-lower-camel.json", trial, first, repeat, repaired, findings)
    print(json.dumps({"camelRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": len(findings)}))
