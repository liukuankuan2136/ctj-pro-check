"""按固定 Git 版本验收圆括号、语句块、赋值及其他运算符的间距。"""

import json

from init import commit, git, write
from songshan_fixture import JAVA
from verify import REPO, require

PAREN, OPERATOR = ("SS-01-03-02", "SS-01-03-04")
OLD = JAVA + "OldPunctuation.java"
NEW = JAVA + "NewPunctuation.java"
GOOD = JAVA + "GoodPunctuation.java"
UNKNOWN = JAVA + "UnicodePunctuation.java"
BAD = """    boolean check(int value, int limit) {
        if ( value>limit ){}
        int selected=value +  -1;
        selected+=1;
        return selected<0 ?true:false;
    }
"""


def source(name, body):
    return "package example;\nclass " + name + " {\n" + body + "}\n"


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    old = source("OldPunctuation", BAD)
    write(repo, OLD, old)
    base = commit(repo, "baseline punctuation issues", 19)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + old)
    write(repo, NEW, source("NewPunctuation", BAD))
    good = """    int clean(int n, Object data) {
        if (data instanceof String text) {}
        var values = new java.util.ArrayList<Integer>();
        values.add(
            n
        );
        int value = read() + (n >>> 1);
        value = value
                + -n;
        return (int)value;
    }
    int read() { return 0; }
"""
    write(repo, GOOD, source("GoodPunctuation", good))
    write(repo, UNKNOWN, r'package example; class UnicodePunctuation { String value = "\u0020"; }' + "\n")
    return base, commit(repo, "add punctuation issues", 20)


def punctuation_rules(app, binding, preview, record_batch, examples=None):
    initial = app.snapshot()
    bindings = [binding(rule) for rule in (PAREN, OPERATOR)]
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(initial, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 10
            and all(hit["subjectPath"] == NEW for hit in fresh), {"coverage": first["coverage"], "hits": fresh})
    for rule, lines in ((PAREN, [4, 4, 4]), (OPERATOR, [4, 5, 5, 6, 7, 7, 7])):
        require(sorted(hit["evidence"][0]["startLine"] for hit in fresh if hit["ruleId"] == rule) == lines, fresh)
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 10, first["rawHits"])
    for path, status in ((GOOD, "PASS"), (UNKNOWN, "NOT_COVERED")):
        require({row["ruleId"] for row in first["coverage"] if row["path"] == path and row["status"] == status}
                == {PAREN, OPERATOR}, first["coverage"])
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    ids = {hit["findingId"] for hit in fresh}
    require(repeat["createdFindingCount"] == 0 and {hit["findingId"] for hit in repeat["newHits"]} == ids, repeat)
    fixed = """    boolean check(int value, int limit) {
        if (value > limit) {}
        int selected = value + -1;
        selected += 1;
        return selected < 0 ? true : false;
    }
"""
    write(app.repo, NEW, source("NewPunctuation", fixed))
    commit(app.repo, "fix Java punctuation spacing", 21)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and len(repaired["rawHits"]) == 10, repaired)
    findings = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == repaired["runId"]
                        for row in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-16-java-punctuation.json", trial, first, repeat, repaired, findings)
    print(json.dumps({"punctuationRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": repeat["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": repaired["headSha"], "resolvedFindings": sorted(ids)}))
