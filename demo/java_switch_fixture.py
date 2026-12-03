"""验证 switch 的默认路径、落空说明和枚举表达式穷尽性。"""

import json

from init import commit, git, write
from verify import REPO, require

RULE = "SS-01-08-01"
MAIN = "app-web/src/main/java/control/"
OLD, NEW, GOOD = (MAIN + file for file in ("OldBranches.java", "NewBranches.java", "GoodBranches.java"))
BAD = """        switch (input) {
            case 1: input++;
            case 2: break;
        }
        switch (input) {
            default -> input++;
            case 7 -> input = 0;
        }
"""
FIXED = """        switch (input) {
            case 1: input++;
                // fall through to case 2
            case 2: break;
            default: break;
        }
        switch (input) {
            case 7 -> input = 0;
            default -> input++;
        }
"""


def source(name, body):
    return "package control;\nfinal class " + name + " {\n    void review(int input) {\n" + body + "    }\n}\n"


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, OLD, source("OldBranches", BAD))
    write(repo, NEW, source("NewBranches", FIXED))
    base = commit(repo, "baseline switch clauses and intentional fall through", 81)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + source("OldBranches", BAD))
    write(repo, NEW, source("NewBranches", BAD))
    write(repo, GOOD, """package control;
final class GoodBranches {
    enum Mode { FULL, PARTIAL }
    int value(Mode mode) {
        return switch (mode) {
            case FULL -> 1;
            case PARTIAL -> 0;
        };
    }
    int narrow(int input) {
        switch (input) {
            case 0:
            case 1:
                if (input == 0) { return 0; } else { return 1; }
            default:
                return -1;
        }
    }
}
""")
    return base, commit(repo, "introduce uncovered switch paths", 82)


def verify_switch(app, binding, preview, record_batch, examples=None):
    previous = app.snapshot()
    bindings = [binding(RULE)]
    trial = preview(app, previous, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 1, trial)
    release = app.publish(previous, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 3
            and all(hit["subjectPath"] == NEW for hit in fresh)
            and {hit["evidence"][0]["startLine"] for hit in fresh} == {4, 5, 9}, fresh)
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 3, first["rawHits"])
    require(any(row["path"] == GOOD and row["status"] == "PASS" for row in first["coverage"]), first["coverage"])
    ids = {hit["findingId"] for hit in fresh}
    again = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(again["createdFindingCount"] == 0 and {hit["findingId"] for hit in again["newHits"]} == ids, again)
    write(app.repo, NEW, source("NewBranches", FIXED) + "\n")
    fixed = commit(app.repo, "record explicit switch fall through and place default last", 83)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"], repaired)
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-36-java-switch.json", trial, first, again, repaired, findings)
    print(json.dumps({"javaSwitchRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": again["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": fixed,
                      "resolvedFindings": sorted(ids)}))
