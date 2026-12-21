"""验收客户端实际提示和第三方错误传播材料。"""

from datetime import datetime, timezone
import json

from init import commit, git, write
from java_evidence_probe import JavaEvidenceProbe
from songshan_fixture import JAVA
from verify import DEV, REPO, require

TIP, DEPENDENCY = ("SS-02-01-07", "SS-02-01-09")
RULES = (TIP, DEPENDENCY)
SUBJECT = JAVA + "FailureDelivery.java"
PROBE = "app-web/src/test/java/example/FailureDeliveryProbe.java"
ACTIONS = {"zh-CN": "请调整日期后重新提交", "en-US": "Choose another date and submit again"}
GOOD = """package example;

import java.util.Map;

class FailureDelivery {
    static Map<String, String> response(String locale) {
        String tip = locale.equals("zh-CN") ? "请调整日期后重新提交" : "Choose another date and submit again";
        return Map.of("code", "A0130", "userTip", tip);
    }

    static Map<String, String> show(Map<String, String> response) {
        return Map.of("visible", response.get("userTip"), "diagnostic", response.get("code"));
    }

    static void fromDependency(String remoteCode) {
        try {
            throw new RemoteFailure(remoteCode);
        } catch (RemoteFailure failure) {
            String code = switch (failure.code) {
                case "C0031" -> "B0101";
                case "C0032" -> "B0102";
                default -> "B0109";
            };
            throw new LocalFailure(code, failure.code, failure);
        }
    }

    static class RemoteFailure extends RuntimeException {
        final String code;

        RemoteFailure(String code) {
            super(code);
            this.code = code;
        }
    }

    static class LocalFailure extends RuntimeException {
        final String code;
        final String originalCode;

        LocalFailure(String code, String originalCode, Throwable cause) {
            super(code, cause);
            this.code = code;
            this.originalCode = originalCode;
        }
    }
}
"""
BAD = (GOOD.replace('response.get("userTip")', 'response.get("code")').replace('-> "B0101"', '-> "B0102"')
       .replace('new LocalFailure(code, failure.code, failure)', 'new LocalFailure(code, null, null)'))
HARNESS = """package example;

import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.util.List;

class FailureDeliveryProbe {
    public static void main(String[] args) {
        System.setOut(new PrintStream(System.out, true, StandardCharsets.UTF_8));
        for (String locale : List.of("zh-CN", "en-US")) {
            var response = FailureDelivery.response(locale);
            var shown = FailureDelivery.show(response);
            System.out.println("TIP|" + locale + "|" + response.get("code") + "|" + shown.get("visible")
                    + "|" + shown.get("diagnostic"));
        }
        for (String code : List.of("C0031", "C0032", "NEW_EXTERNAL_CODE")) {
            try {
                FailureDelivery.fromDependency(code);
            } catch (FailureDelivery.LocalFailure failure) {
                String cause = failure.getCause() instanceof FailureDelivery.RemoteFailure remote ? remote.code : "";
                System.out.println("DEPENDENCY|" + code + "|" + failure.code + "|"
                        + (failure.originalCode == null ? "" : failure.originalCode) + "|" + cause);
            }
        }
    }
}
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, PROBE, HARNESS)
    write(repo, SUBJECT, GOOD)
    base = commit(repo, "baseline error tips and upstream failure mapping", 50)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, BAD)
    return base, commit(repo, "expose diagnostic code and drop dependency cause", 51)


def verify_delivery(app, binding, preview, record_batch, examples=None):
    module, environment, target = "app-web", "controlled-error-delivery-ci", "date-submit"
    initial = app.snapshot()
    bindings = [dict(binding(rule), parameters={"evidenceSubject": SUBJECT, "evidenceEnvironment": environment,
                                               "evidenceTarget": target}) for rule in RULES]
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(initial, bindings)
    probe = JavaEvidenceProbe()

    def materials(revision):
        rows = probe.observe(app.repo, revision, (SUBJECT, PROBE), "example.FailureDeliveryProbe")
        require(len(rows) == 5, rows)
        artifact = "ci://failure-delivery/" + revision
        common = {"testCase": target, "jobId": "failure-probe-" + revision[:12], "artifact": artifact,
                  "scenario": "invalid-date-or-remote-failure", "inputBoundary": "two locales and upstream codes",
                  "assertion": "localized tip, local mapping and original diagnostic code"}
        display, dependencies = [], []
        for index, row in enumerate(rows):
            kind, *observed = row.split("|")
            reference = artifact + "/case/" + str(index + 1)
            if kind == "TIP":
                locale, code, shown, diagnostic = observed
                display.append({"errorScenario": "restricted-date", "locale": locale, "observationStatus": "OBSERVED",
                                "responseCode": code, "shownText": shown, "diagnosticCode": diagnostic,
                                "responseRef": reference + "/response", "displayRef": reference + "/display"})
            else:
                remote, local, diagnostic, cause = observed
                dependencies.append({"upstreamCode": remote, "observedLocalCode": local,
                                     "diagnosticOriginalCode": diagnostic, "causeCodes": [cause] if cause else [],
                                     "observationStatus": "OBSERVED", "dependencyTraceRef": reference + "/remote",
                                     "localTraceRef": reference + "/local"})
        return {
            TIP: dict(common, presentationPolicyRef="contract://date-submit/actions", samples=display,
                      presentations=[{"errorScenario": "restricted-date", "locale": locale, "actionFragment": action,
                                      "diagnosticRequired": True} for locale, action in ACTIONS.items()]),
            DEPENDENCY: dict(common, dependencyId="synthetic-scheduling-dependency",
                             mappingRef="contract://date-submit/remote-errors", samples=dependencies,
                             unknownCodeFallback="B0109", requireExceptionCause=True,
                             mappings=[{"upstreamCode": "C0031", "localCode": "B0101"},
                                       {"upstreamCode": "C0032", "localCode": "B0102"}]),
        }

    def submit(rule, material, revision=None, expected=201, token=None, **overrides):
        data = {"ruleId": rule, "ruleVersion": "1.7.0", "headSha": revision or app.head, "moduleKey": module,
                "subjectPath": SUBJECT, "environment": environment, "sourceRef": material["artifact"],
                "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material, **overrides}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **options)

    def statuses(run):
        return {review["ruleId"]: review["status"] for review in run["evidenceReviews"]}

    original = materials(app.base)
    introduced = materials(app.head)
    unreported = app.runtime(app.scan())
    require(statuses(unreported) == dict.fromkeys(RULES, "NOT_COVERED"), unreported["coverage"])
    for rule in RULES:
        submit(rule, introduced[rule], expected=400, ruleVersion="1.6.0")
        submit(rule, introduced[rule], expected=403, token=DEV)
    gaps = [submit(rule, dict(introduced[rule], samples=[])) for rule in RULES]
    incomplete = app.runtime(app.scan())
    require(statuses(incomplete) == dict.fromkeys(RULES, "NOT_COVERED") and not incomplete["newHits"],
            incomplete["coverage"])
    baseline = [submit(rule, original[rule], app.base) for rule in RULES]
    failures = [submit(rule, introduced[rule]) for rule in RULES]
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 2
            and statuses(first) == dict.fromkeys(RULES, "HIT"), first["evidenceReviews"])
    ids = {item["findingId"] for item in first["newHits"]}
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and {item["findingId"] for item in repeat["newHits"]} == ids, repeat)
    write(app.repo, SUBJECT, GOOD + "\n// 已核对本地提示及原始错误链。\n")
    fixed = commit(app.repo, "restore actionable tips and original dependency cause", 52)
    uncovered = app.runtime(app.scan())
    require(statuses(uncovered) == dict.fromkeys(RULES, "NOT_COVERED")
            and all(app.call("/findings/" + item)["status"] != "RESOLVED" for item in ids), uncovered["coverage"])
    fixed_material = materials(fixed)
    accepted = [submit(rule, fixed_material[rule], fixed) for rule in RULES]
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and statuses(repaired) == dict.fromkeys(RULES, "PASS"), repaired["evidenceReviews"])
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-47-error-delivery.json", trial, first, repeat, repaired, findings,
                 reports=[*gaps, *baseline, *failures, *accepted],
                 missingRecheck={key: uncovered[key] for key in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"errorDeliveryRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": len(findings)}))
