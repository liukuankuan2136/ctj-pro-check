"""按固定类型符号验收包装值、列表视图及正则调用。"""

import json

from init import commit, git, write
from verify import REPO, require

BOXED, SUBLIST, REGEX = ("SS-01-04-07", "SS-01-06-05", "SS-01-11-01")
RULES = (BOXED, SUBLIST, REGEX)
MAIN = "app-web/src/main/java/api/"
OLD, NEW, GOOD, UNKNOWN = (MAIN + name for name in ("OldApi.java", "NewApi.java", "GoodApi.java", "UnknownApi.java"))


def java(name, compare, sublist, condition):
    return f"""package api;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.regex.Pattern;

final class {name} {{
    private static final String EXPRESSION = "[a-z]+" + "[0-9]*";
    private static final Pattern COMPILED = Pattern.compile(EXPRESSION);

    boolean same(Integer a, Integer b) {{
        return {compare};
    }}

    List<String> subset(ArrayList<String> records) {{
        final List<String> first = records.subList(0, 1);
        final List<String> copy = first;
        return {sublist};
    }}

    boolean contains(List<String> records) {{
        for (String value : records) {{
            if ({condition}) {{
                return true;
            }}
        }}
        return false;
    }}
}}
"""


BAD = ("a == b", "(ArrayList<String>) copy", 'Pattern.compile(EXPRESSION).matcher(value).matches() || value.matches("yes|no")')
FIXED = ("Objects.equals(a, b)", "new ArrayList<>(copy)", "COMPILED.matcher(value).matches()")


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, OLD, java("OldApi", *BAD))
    write(repo, NEW, java("NewApi", *FIXED))
    base = commit(repo, "baseline API symbol and list view contracts", 71)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + java("OldApi", *BAD))
    write(repo, NEW, java("NewApi", *BAD))
    write(repo, GOOD, """package api;
import java.util.regex.Pattern;
final class GoodApi {
    static final class Integer {}
    static final class ArrayList {
        ArrayList subList(int first, int last) { return this; }
    }
    boolean same(Integer a, Integer b) { return a == b; }
    boolean mixed(java.lang.Integer a, int b) { return a != null && a == b; }
    ArrayList subset(ArrayList items) { return (ArrayList) items.subList(0, 1); }
    boolean ordered(String text) {
        for (Pattern p = Pattern.compile("a+"); p.matcher(text).matches();) {
            return true;
        }
        return false;
    }
}
""")
    write(repo, UNKNOWN, """package api;
final class UnknownApi {
    boolean same(Integer a, MissingType b) { return a == b; }
    Object subset(MissingType value) { return (java.util.ArrayList<?>) value.subList(0, 1); }
    void dynamic(String expression) {
        for (int i = 0; i < 3; i++) {
            java.util.regex.Pattern.compile(expression);
        }
    }
}
""")
    return base, commit(repo, "introduce API misuse and preserve unrelated controls", 72)


def verify_contracts(app, binding, preview, record_batch, examples=None):
    bindings = [binding(rule) for rule in RULES]
    previous = app.snapshot()
    trial = preview(app, previous, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 3, trial)
    release = app.publish(previous, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 4
            and {hit["ruleId"] for hit in fresh} == set(RULES)
            and all(hit["subjectPath"] == NEW for hit in fresh), fresh)
    one = next(hit for hit in fresh if hit["ruleId"] == SUBLIST)
    require([location["startLine"] for location in one["evidence"]] == [18, 16]
            and "return (ArrayList<String>) copy;" in one["evidence"][0]["anchorText"]
            and "records.subList(0, 1)" in one["evidence"][1]["anchorText"], one["evidence"])
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 4, first["rawHits"])
    coverage = {(row["ruleId"], row["path"], row["status"]) for row in first["coverage"]}
    require({(rule, GOOD, "PASS") for rule in RULES} <= coverage
            and {(rule, UNKNOWN, "NOT_COVERED") for rule in RULES} <= coverage, coverage)
    ids = {hit["findingId"] for hit in fresh}
    again = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(again["createdFindingCount"] == 0 and {hit["findingId"] for hit in again["newHits"]} == ids, again)
    write(app.repo, NEW, java("NewApi", *FIXED) + "\n")
    fixed = commit(app.repo, "fix boxed equality, view use and regex compilation", 73)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"], repaired)
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-33-java-api-contracts.json", trial, first, again, repaired, findings)
    print(json.dumps({"javaApiContractsRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": again["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": fixed,
                      "resolvedFindings": sorted(ids)}))
