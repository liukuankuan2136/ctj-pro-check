"""验证循环中的字符串累计和 Map 键值遍历。"""

import json

from init import commit, git, write
from verify import REPO, require

STRINGS, MAP = ("SS-01-04-23", "SS-01-06-18")
RULES = (STRINGS, MAP)
MAIN = "app-web/src/main/java/iteration/"
NEW, OLD, GOOD, UNKNOWN = (MAIN + file for file in ("NewLoops.java", "OldLoops.java", "GoodLoops.java", "UnknownLoops.java"))


def java(name, string_body, map_body):
    return f"""package iteration;
import java.util.List;
import java.util.Map;
final class {name} {{
    String join(List<String> parts) {{
{string_body}
    }}
    int total(Map<String, Integer> points) {{
        int total = 0;
{map_body}
        return total;
    }}
}}
"""


BAD = ("""        String result = "";
        for (String part : parts) {
            result += part;
            result = result + ",";
        }
        return result;""",
       """        for (String key : points.keySet()) {
            total += points.get(key);
        }""")
FIXED = ("""        StringBuilder result = new StringBuilder();
        for (String part : parts) {
            result.append(part);
            result.append(",");
        }
        return result.toString();""",
         """        for (var entry : points.entrySet()) {
            total += entry.getValue();
        }""")


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, OLD, java("OldLoops", *BAD))
    write(repo, NEW, java("NewLoops", *FIXED))
    base = commit(repo, "baseline local iteration samples", 89)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + java("OldLoops", *BAD))
    write(repo, NEW, java("NewLoops", *BAD))
    write(repo, GOOD, java("GoodLoops", """        String reset = "";
        for (String part : parts) {
            String independent = "prefix:";
            independent += part;
            reset = "-";
            reset += part;
            if (independent.length() > 20) { return independent; }
        }
        return "";""", """        for (String key : points.keySet()) {
            total += key.length();
        }"""))
    write(repo, UNKNOWN, """package iteration;
import java.util.List;
import java.util.Map;
final class UnknownLoops {
    String segments(List<String> parts) {
        String result = "";
        for (String part : parts) {
            if (part.isEmpty()) { result = ""; }
            result = result + part;
        }
        return result;
    }
    int lookup(Map<Integer, Integer> points) {
        int total = 0;
        for (Integer key : points.keySet()) {
            key++;
            total += points.get(key);
        }
        return total;
    }
}
""")
    return base, commit(repo, "add definite and ambiguous loop changes", 90)


def verify_iteration(app, binding, preview, record_batch, examples=None):
    previous = app.snapshot()
    bindings = [binding(rule) for rule in RULES]
    trial = preview(app, previous, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(previous, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 3
            and {(hit["ruleId"], hit["subjectPath"]) for hit in fresh} == {(STRINGS, NEW), (MAP, NEW)}, fresh)
    map_hit = next(hit for hit in fresh if hit["ruleId"] == MAP)
    require("points.get(key)" in map_hit["evidence"][0]["anchorText"]
            and "points.keySet()" in map_hit["evidence"][1]["anchorText"], map_hit["evidence"])
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 3, first["rawHits"])
    coverage = {(row["ruleId"], row["path"], row["status"]) for row in first["coverage"]}
    require({(rule, GOOD, "PASS") for rule in RULES} <= coverage
            and {(rule, UNKNOWN, "NOT_COVERED") for rule in RULES} <= coverage, coverage)
    ids = {hit["findingId"] for hit in fresh}
    again = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(again["createdFindingCount"] == 0 and {hit["findingId"] for hit in again["newHits"]} == ids, again)
    write(app.repo, NEW, java("NewLoops", *FIXED) + "\n")
    fixed = commit(app.repo, "reuse builder and iterate entries", 91)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"], repaired)
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-38-java-iteration.json", trial, first, again, repaired, findings)
    print(json.dumps({"javaIterationRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": again["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": fixed,
                      "resolvedFindings": sorted(ids)}))
