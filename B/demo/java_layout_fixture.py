"""在固定提交中验证 Java 花括号、物理行与续行。"""

import json

from init import commit, git, write
from songshan_fixture import JAVA
from verify import REPO, require

BRACES, WRAPPING = ("SS-01-03-01", "SS-01-03-08")
OLD = JAVA + "OldLayout.java"
NEW = JAVA + "NewLayout.java"
GOOD = JAVA + "GoodLayout.java"
UNKNOWN = JAVA + "UnicodeLayout.java"
BAD = """    int calculate(boolean flag, int left) {
        if (flag)
        { left++; }
        else { }
        int value = left +
            2;
        value =
            1;
        String label = String.valueOf(left).
            trim();
        return select
            (label.length()
        , value);
    }
    int select(int a, int b) {
        return a + b;
    }
""" + "    // " + "值" * 114 + "\n"

FIXED = """    int calculate(boolean flag, int left) {
        if (flag) {
            left++;
        } else {}
        int value = left
            + 2;
        value
            = 1;
        String label = String.valueOf(left)
            .trim();
        return select(label.length(),
            value);
    }
    int select(int a, int b) {
        return a + b;
    }
""" + "    // " + "值" * 113 + "\n"


def source(name, body):
    return "package example;\nclass " + name + " {\n" + body + "}\n"


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    old = source("OldLayout", BAD)
    write(repo, OLD, old)
    base = commit(repo, "baseline source layout issues", 93)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + old)
    write(repo, NEW, source("NewLayout", BAD))
    write(repo, GOOD, source("GoodLayout", FIXED + """    int[] entries = {1, 2};
    Runnable action = () -> {
        System.out.println("{literal}");
    };
    static {
        System.out.println("initialization");
    }
    CharSequence text = """
        + '"""\n        { text block }\n        """;\n' + """    void control(boolean flag) {
        do {
            flag = false;
        } while (flag);
        try {
            action.run();
        } catch (RuntimeException failure) {
            throw failure;
        } finally {
            entries.clone();
        }
    }
    int branch(int value) {
        return switch (value) {
            case 1 -> {
                yield 1;
            }
            default -> 0;
        };
    }
"""))
    write(repo, UNKNOWN, 'package example;\nclass UnicodeLayout {\n    String value = "\\u0020";\n}\n')
    return base, commit(repo, "add Java layout issues", 94)


def verify_layout(app, binding, preview, record_batch, examples=None):
    initial = app.snapshot()
    bindings = [binding(rule) for rule in (BRACES, WRAPPING)]
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(initial, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and all(hit["subjectPath"] == NEW for hit in fresh),
            {"coverage": first["coverage"], "hits": fresh})
    expected = {
        BRACES: {"opening": [5], "body-start": [5], "body-end": [5], "continuation": [5], "empty": [6]},
        WRAPPING: {"width": [20], "operator": [7, 9], "dot": [11], "parenthesis": [14], "comma": [15], "indent": [15]},
    }
    for rule, rows in expected.items():
        positions = {}
        for hit in fresh:
            if hit["ruleId"] == rule:
                positions.setdefault(hit["details"]["check"], []).append(hit["evidence"][0]["startLine"])
        require({key: sorted(value) for key, value in positions.items()} == rows, {"rule": rule, "positions": positions})
    width = next(hit["details"] for hit in fresh if hit["details"]["check"] == "width")
    require(width["characters"] == 121 and width["utf8Bytes"] == 349 and width["displayColumns"] == 235, width)
    require(first["createdFindingCount"] == len(fresh)
            and sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                    for hit in first["rawHits"]) == len(fresh), first["rawHits"])
    for path, status in ((GOOD, "PASS"), (UNKNOWN, "NOT_COVERED")):
        require({row["ruleId"] for row in first["coverage"] if row["path"] == path and row["status"] == status}
                == {BRACES, WRAPPING}, first["coverage"])
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    ids = {hit["findingId"] for hit in fresh}
    require(repeat["createdFindingCount"] == 0 and {hit["findingId"] for hit in repeat["newHits"]} == ids, repeat)
    write(app.repo, NEW, source("NewLayout", FIXED))
    commit(app.repo, "fix Java source layout", 95)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and len(repaired["rawHits"]) == len(fresh), repaired)
    findings = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == repaired["runId"]
                        for row in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-39-java-layout.json", trial, first, repeat, repaired, findings)
    print(json.dumps({"layoutRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": repaired["headSha"], "resolvedCount": len(findings)}))
