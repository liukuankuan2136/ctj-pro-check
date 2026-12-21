"""用合成测试框架记录断言，并校验源码与 CI 命中共享待办。"""

import json
from datetime import datetime, timezone

from init import commit, git, write
from java_evidence_probe import JavaEvidenceProbe
from verify import DEV, REPO, require

RULE = "SS-03-01-02"
ROOT = "app-web/src/test/java/"
SUBJECT = ROOT + "example/AutomationTest.java"
GAP = ROOT + "example/UnknownFlow.java"
CUSTOM = ROOT + "example/CustomAnnotation.java"
OUTSIDE = "app-web/src/main/java/example/Unrelated.java"
TEST = ROOT + "org/junit/jupiter/api/Test.java"
ASSERTIONS = ROOT + "org/junit/jupiter/api/Assertions.java"
PROBE = ROOT + "example/AutomationProbe.java"
TARGET = "example.AutomationTest#exercise()"
ANNOTATION = """package org.junit.jupiter.api;
import java.lang.annotation.*;
@Retention(RetentionPolicy.RUNTIME)
public @interface Test {}
"""
FRAMEWORK = """package org.junit.jupiter.api;
public class Assertions {
    public static int automatic, exception;
    public static void assertEquals(int expected, int actual) {
        automatic++;
        if (expected != actual) {
            throw new AssertionError();
        }
    }
    public static void assertThrows(Class<? extends Throwable> type, Runnable callback) {
        exception++;
        try {
            callback.run();
        } catch (Throwable failure) {
            if (type.isInstance(failure)) {
                return;
            }
            throw new AssertionError(failure);
        }
        throw new AssertionError("missing exception");
    }
}
"""
HARNESS = """package example;
import org.junit.jupiter.api.Assertions;
public class AutomationProbe {
    public static void main(String[] args) {
        new AutomationTest().exercise();
        System.out.println(Assertions.automatic + "|" + Assertions.exception);
    }
}
"""
GOOD = """package example;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
class AutomationTest {
    @Test void exercise() {
        assertThrows(IllegalArgumentException.class, () -> { throw new IllegalArgumentException(); });
    }
    @Test void readsInput() {
        assertEquals(4, new java.util.Scanner("4").nextInt());
    }
    @Test void checksBothBranches() {
        if (System.nanoTime() > 0) {
            assertEquals(4, 2 + 2);
            return;
        }
        check();
    }
    private void check() {
        assertEquals(4, 2 + 2);
    }
"""
OLD = """    @Test void existingManual() {
        System.out.println(4);
    }
"""
BAD = (GOOD.replace("assertThrows(IllegalArgumentException.class, () -> { throw new IllegalArgumentException(); });",
                    "System.out.println(2 + 2);")
       .replace('assertEquals(4, new java.util.Scanner("4").nextInt());',
                "var input = new java.util.Scanner(System.in);\n        assertEquals(4, input.nextInt());")
       .replace("        check();", "        System.out.println(4);"))


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, TEST, ANNOTATION)
    write(repo, ASSERTIONS, FRAMEWORK)
    write(repo, PROBE, HARNESS)
    write(repo, SUBJECT, GOOD + OLD + "}\n")
    base = commit(repo, "baseline of test automation", 10)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, BAD + "\n" + OLD + "}\n")
    write(repo, GAP, """package example;
import org.junit.jupiter.api.Test;
class UnknownFlow {
    @Test void loop() {
        for (int i = 0; i < 2; i++) {
            org.junit.jupiter.api.Assertions.assertEquals(i, i);
        }
    }
}
""")
    write(repo, CUSTOM, """package example;
class CustomAnnotation {
    @interface Test {}
    @Test void otherFramework() { System.out.println(4); }
}
""")
    write(repo, OUTSIDE, "package example; class Unrelated {}\n")
    return base, commit(repo, "assertions replaced by manual verification", 11)


def verify_automation(app, binding, preview, record_batch, examples=None):
    initial = app.snapshot()
    parameters = {"evidenceSubject": SUBJECT, "evidenceEnvironment": "demo-jvm", "evidenceTarget": TARGET}
    selected = [dict(binding(RULE), parameters=parameters)]
    release_preview = preview(app, initial, selected)
    require(not release_preview["conflicts"] and release_preview["triggerableRuleCount"] == 1, release_preview)
    release = app.publish(initial, selected)
    probe = JavaEvidenceProbe()

    def material(revision):
        *printed, counts = probe.observe(app.repo, revision, (TEST, ASSERTIONS, SUBJECT, PROBE), "example.AutomationProbe")
        automatic, exception = map(int, counts.split("|"))
        artifact = "ci://test-automation/" + revision
        return {"testCase": TARGET, "jobId": revision[:12], "artifact": artifact,
                "frameworkVersion": "synthetic-junit-adapter-1", "scenario": TARGET, "inputBoundary": "fixed invocation",
                "assertion": "record automatic checks", "executions": [
                    {"traceRef": artifact + "#exercise", "outcome": "EXECUTED", "interactionTraceComplete": True,
                     "assertionTraceComplete": True, "requiresInteractiveInput": False,
                     "requiresManualOutputCheck": bool(printed) and automatic + exception == 0,
                     "automaticAssertions": automatic, "frameworkExceptionAssertions": exception}]}

    def submit(evidence, revision=None, expected=201, token=None, **overrides):
        data = {"ruleId": RULE, "ruleVersion": "1.7.0", "headSha": revision or app.head, "moduleKey": "app-web",
                "subjectPath": SUBJECT, "environment": "demo-jvm", "sourceRef": evidence["artifact"],
                "collectedAt": datetime.now(timezone.utc).isoformat(), "material": evidence, **overrides}
        opts = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **opts)

    baseline = submit(material(app.base), app.base)
    head = material(app.head)
    submit(head, expected=400, ruleVersion="1.6.0")
    submit(head, expected=403, token=DEV)
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 3, first)
    require(first["evidenceReviews"][0]["status"] == "NOT_COVERED", first["evidenceReviews"])
    require(any(c["path"] == GAP and c["status"] == "NOT_COVERED" for c in first["coverage"]), first["coverage"])
    require(any(c["path"] == CUSTOM and c["status"] == "PASS" for c in first["coverage"]), first["coverage"])
    require(any(c["path"] == OUTSIDE and c["status"] == "NOT_TRIGGERED" for c in first["coverage"]), first["coverage"])
    require(sum("existingManual()" in h["evidence"][0]["symbol"] for h in first["rawHits"]) == 1
            and all("existingManual()" not in h["evidence"][0]["symbol"] for h in first["newHits"]), first["newHits"])
    failed = submit(head)
    require(failed["status"] == "HIT", failed)
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    ids = {item["findingId"] for item in first["newHits"]}
    require(repeat["createdFindingCount"] == 0 and {item["findingId"] for item in repeat["newHits"]} == ids, repeat)
    shared = next(item for item in repeat["newHits"] if item["evidence"][0]["symbol"] == TARGET)
    require(shared["details"]["evidenceIds"] == [failed["evidenceId"]] and len(shared["evidence"]) == 2, shared)
    partial = BAD.replace("System.out.println(2 + 2);",
                          "assertThrows(IllegalArgumentException.class, () -> { throw new IllegalArgumentException(); });")
    write(app.repo, SUBJECT, partial + "\n" + OLD + "}\n")
    commit(app.repo, "restore the shared case before receiving CI evidence", 12)
    uncovered = app.runtime(app.scan())
    require(uncovered["evidenceReviews"][0]["status"] == "NOT_COVERED"
            and app.call("/findings/" + shared["findingId"])["status"] != "RESOLVED", uncovered["coverage"])
    write(app.repo, SUBJECT, GOOD + "\n" + OLD + "}\n")
    fixed = commit(app.repo, "verify test results automatically", 13)
    accepted = submit(material(fixed), fixed)
    repaired = app.runtime(app.scan())
    require(not repaired["newHits"] and repaired["evidenceReviews"][0]["status"] == "PASS", repaired["evidenceReviews"])
    findings = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(finding["status"] == "RESOLVED" and finding["resolvedRunId"] == repaired["runId"]
                for finding in findings), findings)
    record_batch(examples, "rule-executors-49-test-automation.json", release_preview, first, repeat, repaired, findings,
                 evidenceReports=[baseline, failed, accepted],
                 missingRecheck={key: uncovered[key] for key in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"testAutomationRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": len(findings)}))
