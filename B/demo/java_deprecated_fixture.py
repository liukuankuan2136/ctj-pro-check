"""核对弃用 API 和可由集合赋值目标推断的类型参数。"""

import json

from init import commit, git, write
from verify import REPO, require

RULE, DIAMOND = ("SS-01-04-05", "SS-01-06-16")
MAIN = "app-web/src/main/java/legacy/"
NEW, OLD, GOOD, UNKNOWN = (MAIN + name for name in ("NewUsage.java", "OldUsage.java", "GoodUsage.java", "MissingUsage.java"))
DROPPED = (
    "static int calendarYear(java.util.Date date) { return date.getYear(); }",
    "static Object tool() { return new OldTool(); }",
    "static void process() { Service.readOld(); }",
    "static void list() { java.util.List<String> rows = new java.util.ArrayList<String>(); }",
)
FIXED = (
    "static int calendarYear(java.time.LocalDate date) { return date.getYear(); }",
    "static Object tool() { return new Object(); }",
    "static void process() { Service.read(); }",
    "static void list() { java.util.List<String> rows = new java.util.ArrayList<>(); }",
)


def source(name, body):
    return "package legacy;\nfinal class " + name + " {\n    " + "\n    ".join(body) + "\n}\n"


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, MAIN + "OldTool.java", "package legacy; @Deprecated final class OldTool {}\n")
    write(repo, MAIN + "Service.java", """package legacy;
final class Service {
    @Deprecated static void readOld() {}
    static void read() {}
}
""")
    write(repo, OLD, source("OldUsage", DROPPED))
    write(repo, NEW, source("NewUsage", FIXED))
    base = commit(repo, "baseline migration from deprecated versions", 74)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + source("OldUsage", DROPPED))
    write(repo, NEW, source("NewUsage", DROPPED))
    write(repo, GOOD, source("GoodUsage", ("void readOld() {}", "void use() { readOld(); }",
                                          "void raw() { java.util.List rows = new java.util.ArrayList<String>(); }",
                                          "void choice() { java.util.List<? extends Number> rows = new java.util.ArrayList<Integer>(); }")))
    write(repo, UNKNOWN, source("MissingUsage", ("void run(MissingDependency dependency) { dependency.open(); }",
                                               "void types() { java.util.List<String> rows = new ExternalList<String>(); }")))
    return base, commit(repo, "introduce uses of explicitly deprecated declarations", 75)


def verify_deprecated(app, binding, preview, record_batch, examples=None):
    bindings = [binding(rule) for rule in (RULE, DIAMOND)]
    previous = app.snapshot()
    trial = preview(app, previous, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(previous, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 4
            and all(hit["subjectPath"] == NEW for hit in fresh), fresh)
    require({hit["details"]["declaringType"] for hit in fresh if hit["ruleId"] == RULE}
            == {"java.util.Date", "legacy.OldTool", "legacy.Service"}, fresh)
    require(sum(hit["ruleId"] == DIAMOND for hit in fresh) == 1, fresh)
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 4, first["rawHits"])
    coverage = {(row["ruleId"], row["path"], row["status"]) for row in first["coverage"]}
    require({(rule, GOOD, "PASS") for rule in (RULE, DIAMOND)} <= coverage
            and {(rule, UNKNOWN, "NOT_COVERED") for rule in (RULE, DIAMOND)} <= coverage, coverage)
    ids = {hit["findingId"] for hit in fresh}
    again = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(again["createdFindingCount"] == 0 and {hit["findingId"] for hit in again["newHits"]} == ids, again)
    write(app.repo, NEW, source("NewUsage", FIXED) + "\n")
    fixed = commit(app.repo, "migrate callers to maintained APIs", 76)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"], repaired)
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    different = [dict(binding(RULE), parameters={"targetJavaFeature": "9999"})]
    wrong = app.publish(app.snapshot(), different)
    mismatch = app.runtime(app.scan())
    require(mismatch["snapshotId"] == wrong["snapshotId"]
            and any(row["path"] == NEW and row["status"] == "NOT_COVERED" for row in mismatch["coverage"]), mismatch)
    record_batch(examples, "rule-executors-34-java-api-modernization.json", trial, first, again, repaired, findings,
                 targetVersionMismatch={key: mismatch[key] for key in ("runId", "snapshotId", "coverage")})
    print(json.dumps({"javaDeprecatedApiRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": again["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": fixed,
                      "resolvedFindings": sorted(ids)}))
