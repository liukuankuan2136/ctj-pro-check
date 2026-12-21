"""验证数组声明与 Javadoc 的词法位置。"""

import json

from init import commit, git, write
from verify import REPO, require

ARRAY, DOC, COMMENT = ("SS-01-01-08", "SS-01-09-01", "SS-01-09-04")
MODULE = "app-web"
MAIN = MODULE + "/src/main/java/decl/"
OLD, NEW, GOOD = (MAIN + name for name in ("OldQuery.java", "NewQuery.java", "GoodQuery.java"))


def java(name, field, parameter, description, statement):
    return f"""package decl;
final class {name} {{
    {field}

    {description}
    void reconcile({parameter}) {{
{statement}
    }}
}}
"""


BAD = ("String records[];", "String [] items", "// Reconciles the supplied records.",
       '        items[0] = "ready"; // Implementation comment for indexing.')
FIXED = ("String[] records;", "String[] items", "/** Reconciles the supplied records. */",
         '        // Implementation comment for indexing.\n        items[0] = "ready";')


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, OLD, java("OldQuery", *BAD))
    write(repo, NEW, java("NewQuery", *FIXED))
    base = commit(repo, "baseline array layout and declaration comments", 68)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + java("OldQuery", *BAD))
    write(repo, NEW, java("NewQuery", *BAD))
    write(repo, GOOD, """package decl;
/** Handles records. */
@Deprecated
final class GoodQuery {
    /** Matrix storage. */
    final int[][] matrix = {{1}};

    /** Accepts a flexible set of arguments. */
    void accept(String... records) {
        // The code below changes local data only.
        String[] local = records;
        local[0] = "accepted"; //noinspection fixture-directive
    }
}
""")
    return base, commit(repo, "add array order and declaration comment regressions", 69)


def verify_declarations(app, binding, preview, record_batch, examples=None):
    bindings = [binding(ARRAY), binding(DOC),
                dict(binding(COMMENT), parameters={"commentDirectivePrefixes": ["noinspection"]})]
    previous = app.snapshot()
    trial = preview(app, previous, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 3, trial)
    release = app.publish(previous, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 4
            and all(hit["subjectPath"] == NEW for hit in fresh), fresh)
    require({(hit["ruleId"], hit["evidence"][0]["startLine"]) for hit in fresh}
            == {(ARRAY, 3), (ARRAY, 6), (DOC, 5), (COMMENT, 7)}, fresh)
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 4, first["rawHits"])
    require({row["ruleId"] for row in first["coverage"] if row["path"] == GOOD and row["status"] == "PASS"}
            == {ARRAY, DOC, COMMENT}, first["coverage"])
    ids = {hit["findingId"] for hit in fresh}
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and {hit["findingId"] for hit in repeat["newHits"]} == ids, repeat)
    write(app.repo, NEW, java("NewQuery", *FIXED) + "\n")
    fixed = commit(app.repo, "use a canonical array declaration and Javadoc", 70)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"], repaired)
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-32-java-source-declarations.json", trial, first, repeat, repaired, findings)
    print(json.dumps({"javaSourceDeclarationsRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": repeat["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": fixed,
                      "resolvedFindings": sorted(ids)}))
