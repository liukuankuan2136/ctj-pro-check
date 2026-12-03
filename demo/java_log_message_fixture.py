"""从固定 Java 快照验证日志参数化与 catch 的 Throwable 参数。"""

from datetime import datetime, timezone
import json

from init import commit, git, write
from verify import REPO, require

PARAMETER, THROWABLE = ("SS-02-03-05", "SS-02-03-09")
MODULE = "app-web"
MAIN = MODULE + "/src/main/java"
OLD, NEW, GOOD, UNKNOWN = (MAIN + "/diag/" + file for file in
                           ("OldAudit.java", "NewAudit.java", "GoodAudit.java", "ExternalFacade.java"))


def java(name, message, catch_log, control=""):
    return f"""package diag;
final class {name} {{
    private static final String PREFIX = "order=";
    void audit(org.slf4j.Logger logger, int id) {{
        {message}
        try {{
            throw new IllegalStateException();
        }} catch (IllegalStateException failure) {{
            {catch_log}
        }}
    }}
    {control}
}}
"""


BAD_LOG = 'logger.warn("order=" + id);'
BAD_CATCH = 'logger.error("order {} failed: {}", id, failure.getMessage());'
GOOD_LOG = 'logger.warn("order={}", id);'
GOOD_CATCH = 'logger.error("order {} failed: {}", id, failure.getMessage(), failure);'


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, MAIN + "/org/slf4j/Logger.java",
          """package org.slf4j;
public interface Logger {
    void warn(String template, Object... values);
    void error(String template, Object... values);
}
""")
    write(repo, OLD, java("OldAudit", BAD_LOG, BAD_CATCH))
    write(repo, NEW, java("NewAudit", GOOD_LOG, GOOD_CATCH))
    base = commit(repo, "baseline parameterized audit logging", 62)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + java("OldAudit", BAD_LOG, BAD_CATCH))
    write(repo, NEW, java("NewAudit", BAD_LOG, BAD_CATCH))
    write(repo, GOOD, java("GoodAudit", 'logger.warn((PREFIX + (2 + 3)));', GOOD_CATCH,
                          """static class FakeLogger { void warn(String text) {} }
    void separate(FakeLogger logger, int id) { logger.warn("different logger type " + id); }"""))
    write(repo, UNKNOWN, """package diag;
import org.slf4j.spi.LoggingEventBuilder;
final class ExternalFacade {
    void check(LoggingEventBuilder logger, String value) {
        try { throw new IllegalStateException(); }
        catch (IllegalStateException failure) {
            logger.log(value + failure.getMessage());
        }
    }
}
""")
    return base, commit(repo, "add runtime concatenation and lost exception stack", 63)


def verify_messages(app, binding, preview, record_batch, examples=None):
    environment, target = "operational-review", "order-error"
    previous = app.snapshot()
    bindings = [binding(PARAMETER), dict(binding(THROWABLE), parameters={"evidenceSubject": NEW,
                "evidenceEnvironment": environment, "evidenceTarget": target})]
    trial = preview(app, previous, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(previous, bindings)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 2
            and {(hit["ruleId"], hit["subjectPath"], hit["evidence"][0]["startLine"]) for hit in fresh}
            == {(PARAMETER, NEW, 5), (THROWABLE, NEW, 9)}, fresh)
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 2, first["rawHits"])
    coverage = {(row["ruleId"], row["path"], row["status"]) for row in first["coverage"]}
    require({(rule, GOOD, "PASS") for rule in (PARAMETER, THROWABLE)} <= coverage
            and {(rule, UNKNOWN, "NOT_COVERED") for rule in (PARAMETER, THROWABLE)} <= coverage, coverage)
    require(first["evidenceReviews"][0]["status"] == "NOT_COVERED", first["evidenceReviews"])
    ids = {hit["findingId"] for hit in fresh}
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and {hit["findingId"] for hit in repeat["newHits"]} == ids, repeat)
    write(app.repo, NEW, java("NewAudit", GOOD_LOG, GOOD_CATCH))
    fixed = commit(app.repo, "retain the throwable and use a message template", 64)
    material = {"reviewScope": target, "reviewRef": "review://logging/order",
                "observations": [
                    {"criterionId": "diagnostic-context", "decision": "SATISFIED",
                     "reference": "ci://logging/order-error-line", "observedFact": "登记的业务订单序号可定位处理动作。"},
                    {"criterionId": "causality", "decision": "SATISFIED",
                     "reference": "ci://logging/order-error-cause", "observedFact": "失败对象保留堆栈，订单序号符合脱敏约定。"},
                ]}
    request = {"ruleId": THROWABLE, "ruleVersion": "1.7.0", "headSha": fixed, "moduleKey": MODULE,
               "subjectPath": NEW, "environment": environment, "sourceRef": "review://logging/order",
               "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material}
    app.call(REPO + "/evidence", method="POST", expected=400, data=dict(request, ruleVersion="1.6.0"))
    accepted = app.call(REPO + "/evidence", method="POST", expected=201, data=request)
    require(accepted["status"] == "PASS", accepted)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and repaired["evidenceReviews"][0]["status"] == "PASS", repaired)
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-30-java-log-messages.json", trial, first, repeat, repaired, findings,
                 reports=[accepted])
    print(json.dumps({"javaLogMessagesRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": repeat["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": fixed,
                      "resolvedFindings": sorted(ids)}))
