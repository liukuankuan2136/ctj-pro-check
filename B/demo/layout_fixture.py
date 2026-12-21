"""用实际 Git 提交验收 Java 控制关键字、行注释及方法行数。"""

import json

from init import commit, git, write
from songshan_fixture import JAVA
from verify import REPO, require

CONTROL, COMMENT, LENGTH = ("SS-01-03-03", "SS-01-03-06", "SS-01-03-11")
OLD = JAVA + "OldLayout.java"
NEW = JAVA + "NewLayout.java"
GOOD = JAVA + "GoodLayout.java"
UNKNOWN = JAVA + "UnknownLayout.java"

BAD_CONTROL = """    void controls(boolean active, int[] values) {
        if(active) {}
        do{} while(active);
        for(int value : values) {}
        //tight
        //  extra
        //\ttab
        //tool:keep
    }
"""


def method(name, blank_lines):
    return (f"    void {name}() {{\n" + "\n" * blank_lines
            + "        /* Comment occupying\n         * several lines. */\n"
            + "        work(); // Inline comment counts as a source line.\n"
            + "    }\n")


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    old = "package example;\nclass OldLayout {\n" + BAD_CONTROL + method("oldLength", 78) + "}\n"
    write(repo, OLD, old)
    base = commit(repo, "baseline formatting violations", 16)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + old)
    write(repo, NEW, "package example;\nclass NewLayout {\n" + BAD_CONTROL + method("longMethod", 78) + "}\n")
    good = '''package example;
class GoodLayout {
    void shortControls(boolean active, int number) {
        if (active) {}
        do {} while (active);
        switch (number) { default -> {} }
        try (var reader = new java.io.StringReader("http://host")) {}
        catch (Exception ignored) {}
        String block = """
                //text inside string
                """;
        //help:configured directive
        // This is spaced.
    }
''' + method("boundary", 77) + "}\n"
    write(repo, GOOD, good)
    write(repo, UNKNOWN, r'''package example;
class UnknownLayout {
    String word = "\u0061";
}
''')
    return base, commit(repo, "introduce code-layout violations", 17)


def layout_rules(app, binding, preview, record_batch, examples=None):
    initial = app.snapshot()
    comment = dict(binding(COMMENT), parameters={"commentDirectivePrefixes": ["tool:", "help:"]})
    invalid = dict(comment, parameters={"commentDirectivePrefixes": [123]})
    require(preview(app, initial, [invalid])["conflicts"], "无效注释指令发布参数必须报冲突")
    bindings = [binding(CONTROL), comment, binding(LENGTH)]
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 3, trial)
    release = app.publish(initial, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 8
            and all(hit["subjectPath"] == NEW for hit in fresh), {"coverage": first["coverage"], "hits": fresh})
    require({rule: sum(hit["ruleId"] == rule for hit in fresh) for rule in (CONTROL, COMMENT, LENGTH)}
            == {CONTROL: 4, COMMENT: 3, LENGTH: 1}, fresh)
    length = next(hit for hit in fresh if hit["ruleId"] == LENGTH)
    require(length["details"]["effectiveLines"] == 81 and length["details"]["maxLines"] == 80, length)
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 8, first["rawHits"])
    for path, status in ((GOOD, "PASS"), (UNKNOWN, "NOT_COVERED")):
        require({row["ruleId"] for row in first["coverage"] if row["path"] == path and row["status"] == status}
                == {CONTROL, COMMENT, LENGTH}, first["coverage"])
    rescan = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    identities = {hit["findingId"] for hit in fresh}
    require(rescan["createdFindingCount"] == 0 and {hit["findingId"] for hit in rescan["newHits"]} == identities, rescan)
    good_control = (BAD_CONTROL.replace("if(", "if (").replace("do{", "do {").replace("while(", "while (")
                    .replace("for(", "for (").replace("//tight", "// tight").replace("//  extra", "// extra")
                    .replace("//\ttab", "// tab"))
    write(app.repo, NEW, "package example;\nclass NewLayout {\n" + good_control + method("longMethod", 77) + "}\n")
    commit(app.repo, "fix layout and shorten the long method", 18)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"] and len(repaired["rawHits"]) == 8, repaired)
    findings = [app.call("/findings/" + finding) for finding in sorted(identities)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == repaired["runId"]
                        for row in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-15-java-layout.json", trial, first, rescan, repaired, findings)
    print(json.dumps({"layoutRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": rescan["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": repaired["headSha"],
                      "resolvedFindings": sorted(identities)}))
