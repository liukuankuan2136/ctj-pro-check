"""验证四空格层级、Tab 的物理位置及文本块边界。"""

import json

from init import commit, git, write
from songshan_fixture import JAVA
from verify import REPO, require

RULE = "SS-01-03-05"
OLD = JAVA + "OldIndent.java"
NEW = JAVA + "NewIndent.java"
GOOD = JAVA + "GoodIndent.java"
UNKNOWN = JAVA + "UnicodeIndent.java"
BODY = [
    (4, "int calculate(boolean flag, int value) {"),
    (8, "if (flag)"),
    (12, "value++;"),
    (8, "else"),
    (12, "value--;"),
    (8, "value = switch (value) {"),
    (12, "case 0 -> {"),
    (16, "yield 1;"),
    (12, "}"),
    (12, "default -> value;"),
    (8, "};"),
    (8, "return value;"),
    (4, "}"),
    (4, 'String message = """'),
    ("\t        ", "{ preserved literal content }"),
    (4, '""";'),
    (4, "String quoted = \"\\t\";"),
    (4, "Runnable task ="),
    (8, "() -> {"),
    (12, "System.out.println(quoted);"),
    (8, "};"),
    (4, "static class Nested {"),
    (8, "@Deprecated"),
    (8, "int read() {"),
    (12, "return 0;"),
    (8, "}"),
    (4, "}"),
    (4, "AutoCloseable closeable ="),
    (8, "new AutoCloseable() {"),
    (12, "@Override"),
    (12, "public void close() {}"),
    (8, "};"),
]
DEVIATIONS = {0: 2, 2: 8, 5: "\t    ", 6: 8, 10: 4, 18: "\t    ", 20: 4, 23: 4}


def source(name, deviations=None):
    rows = []
    for index, (indent, content) in enumerate(BODY):
        indent = (deviations or {}).get(index, indent)
        rows.append((" " * indent if isinstance(indent, int) else indent) + content)
    return "package example;\nclass " + name + " {\n" + "\n".join(rows) + "\n}\n"


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    old = source("OldIndent", DEVIATIONS)
    write(repo, OLD, old)
    base = commit(repo, "baseline Java indentation issues", 96)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + old)
    write(repo, NEW, source("NewIndent", DEVIATIONS))
    write(repo, GOOD, source("GoodIndent"))
    write(repo, UNKNOWN, 'package example;\nclass UnicodeIndent {\n    String value = "\\u0020";\n}\n')
    return base, commit(repo, "add Java indentation issues", 97)


def verify_indent(app, binding, preview, record_batch, examples=None):
    initial = app.snapshot()
    bindings = [binding(RULE)]
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 1, trial)
    release = app.publish(initial, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    positions = {hit["evidence"][0]["startLine"] - 3: hit["details"] for hit in fresh}
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == len(DEVIATIONS)
            and all(hit["subjectPath"] == NEW for hit in fresh) and positions.keys() == DEVIATIONS.keys(),
            {"positions": positions, "coverage": first["coverage"]})
    require({index for index, data in positions.items() if data["containsTab"]} == {5, 18}, positions)
    require(all(positions[index]["expectedSpaces"] == BODY[index][0] for index in {0, 2, 5, 6, 10, 20, 23}),
            positions)
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == len(DEVIATIONS), first["rawHits"])
    for path, status in ((GOOD, "PASS"), (UNKNOWN, "NOT_COVERED")):
        require(any(row["path"] == path and row["ruleId"] == RULE and row["status"] == status
                    for row in first["coverage"]), first["coverage"])
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    ids = {hit["findingId"] for hit in fresh}
    require(repeat["createdFindingCount"] == 0 and {hit["findingId"] for hit in repeat["newHits"]} == ids, repeat)
    write(app.repo, NEW, source("NewIndent"))
    commit(app.repo, "fix Java structural indentation", 98)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and len(repaired["rawHits"]) == len(DEVIATIONS), repaired)
    findings = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == repaired["runId"]
                        for row in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-40-java-indentation.json", trial, first, repeat, repaired, findings)
    print(json.dumps({"indentRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": repaired["headSha"], "resolvedCount": len(findings)}))
