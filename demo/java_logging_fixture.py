"""从固定 Java 源码验证日志门面和生产输出边界。"""

import json

from init import commit, git, write
from verify import REPO, require

BACKEND, CONSOLE = ("SS-02-03-01", "SS-02-03-08")
APP_WEB = "app-web"
MAIN = APP_WEB + "/src/main/java"
EXTRA = APP_WEB + "/jobs/java"
OLD, NEW, GOOD, UNKNOWN = (MAIN + "/logcase/" + name + ".java"
                            for name in ("OldJob", "NewJob", "GoodJob", "UnknownJob"))
EXTRA_JOB = EXTRA + "/logcase/ExtraJob.java"
CLI = MAIN + "/logcase/Cli.java"
ADAPTER = MAIN + "/logcase/Adapter.java"
TEST = APP_WEB + "/src/test/java/logcase/TestJob.java"


def java(name, statements):
    return f"""package logcase;
final class {name} {{
    void run(IllegalStateException failure) {{
{statements}
    }}
}}
"""


BAD = """        new ch.qos.logback.classic.Logger().warn("warning");
        java.lang.System.err.println("warning");
        Runnable retry = failure::printStackTrace;"""
COMPLIANT = """        org.slf4j.Logger logger = message -> {};
        logger.warn("warning");"""
INCOMPLETE = """        ch.qos.logback.classic.MissingLogger.getLogger("warning");"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, MAIN + "/ch/qos/logback/classic/Logger.java",
          "package ch.qos.logback.classic; public class Logger { public void warn(String text) {} }\n")
    write(repo, MAIN + "/org/slf4j/Logger.java",
          "package org.slf4j; public interface Logger { void warn(String text); }\n")
    write(repo, OLD, java("OldJob", BAD))
    write(repo, NEW, java("NewJob", COMPLIANT))
    base = commit(repo, "baseline facade and legacy logging", 46)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + java("OldJob", BAD))
    write(repo, NEW, java("NewJob", BAD))
    write(repo, EXTRA_JOB, java("ExtraJob", "        failure.printStackTrace();"))
    write(repo, CLI, java("Cli", "        System.out.printf(\"%s\", \"result\");"))
    write(repo, ADAPTER, java("Adapter", "        new ch.qos.logback.classic.Logger().warn(\"adapter\");"))
    write(repo, TEST, java("TestJob", BAD))
    write(repo, UNKNOWN, java("UnknownJob", INCOMPLETE))
    write(repo, GOOD, java("GoodJob", COMPLIANT + """
        class System {
            static final java.io.PrintStream out = java.lang.System.out;
        }
        class Trace { void printStackTrace() {} }
        System.out.println("different field symbol");
        new Trace().printStackTrace();"""))
    return base, commit(repo, "add production logging cases and permitted entry points", 47)


def logging_rules(app, binding, preview, record_batch, examples=None):
    initial = app.snapshot()
    params = {"productionSourcePaths": [MAIN, EXTRA], "sourceExceptions": [CLI, ADAPTER]}
    bindings = [dict(binding(rule), parameters=params) for rule in (BACKEND, CONSOLE)]
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(initial, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    expected = {(BACKEND, NEW): [4, 4], (CONSOLE, NEW): [5, 6], (CONSOLE, EXTRA_JOB): [4]}
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 5
            and {(hit["ruleId"], hit["subjectPath"]) for hit in fresh} == set(expected), fresh)
    for (rule, path), lines in expected.items():
        require(sorted(hit["evidence"][0]["startLine"] for hit in fresh
                       if hit["subjectPath"] == path and hit["ruleId"] == rule) == lines, fresh)
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 4, first["rawHits"])
    coverage = {(row["ruleId"], row["path"]): row["status"] for row in first["coverage"]}
    require(coverage[BACKEND, UNKNOWN] == "NOT_COVERED", first["coverage"])
    for rule in (BACKEND, CONSOLE):
        require(coverage[rule, GOOD] == "PASS", first["coverage"])
        require(all(coverage[rule, path] == "NOT_TRIGGERED" for path in (CLI, ADAPTER, TEST)), first["coverage"])
    ids = {hit["findingId"] for hit in fresh}
    rescan = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(rescan["createdFindingCount"] == 0 and {hit["findingId"] for hit in rescan["newHits"]} == ids, rescan)
    write(app.repo, NEW, java("NewJob", BAD.replace(BAD.splitlines()[0], INCOMPLETE)))
    commit(app.repo, "partially repair while a backend symbol remains unresolved", 48)
    partial = app.runtime(app.scan())
    require(any(row["ruleId"] == BACKEND and row["path"] == NEW and row["status"] == "NOT_COVERED"
                for row in partial["coverage"]), partial["coverage"])
    require(all(app.call("/findings/" + item)["status"] != "RESOLVED" for item in ids), partial["runId"])
    write(app.repo, NEW, java("NewJob", COMPLIANT))
    write(app.repo, EXTRA_JOB, java("ExtraJob", COMPLIANT))
    fixed = commit(app.repo, "finish replacing runtime logging calls with the facade", 49)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and repaired["headSha"] == fixed
            and not repaired["newHits"], repaired)
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and repaired["runId"] == item["resolvedRunId"]
                and any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == item["resolvedRunId"]
                        for row in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-25-java-logging.json", trial, first, rescan, repaired, findings,
                 partialRecheck={k: partial[k] for k in ("runId", "headSha", "status", "coverage")})
    print(json.dumps({"javaLoggingRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": rescan["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": fixed,
                      "resolvedFindings": sorted(ids)}))
