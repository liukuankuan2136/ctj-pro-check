"""用 Java、XML、XSD 和响应实测验收已登记的错误码。"""

from datetime import datetime, timezone
import json

from init import commit, git, write
from java_evidence_probe import JavaEvidenceProbe
from songshan_fixture import JAVA
from verify import DEV, REPO, require

SUCCESS, SHAPE = ("SS-02-01-03", "SS-02-01-04")
ENUM = JAVA + "Codes.java"
OLD = JAVA + "OldCodes.java"
DYNAMIC = JAVA + "RuntimeCodes.java"
RESPONSE = JAVA + "CodeResponse.java"
PROBE = "app-web/src/test/java/example/CodeResponseProbe.java"
XML = "app-web/spec/error-codes.xml"
SCHEMA = "app-web/spec/error-code.xsd"
EXTERNAL = "app-web/spec/external-code.xsd"
INVALID = "app-web/spec/invalid-catalog.xml"
UNSELECTED = "app-web/spec/ignored-codes.xml"
REPLY = """package example;

import java.util.Map;

class CodeResponse {
    static Map<String, Object> reply(boolean success, boolean optional) {
        if (success && optional) {
            return Map.of("message", "done");
        }
        return Map.of("code", success ? "00000" : "A0003", "message", success ? "done" : "invalid");
    }
}
"""
REPLY_BAD = REPLY.replace('success ? "00000" : "A0003"', 'success ? 0 : "00000"')
HARNESS = """package example;

class CodeResponseProbe {
    public static void main(String[] args) {
        for (boolean optional : new boolean[] {false, true}) {
            for (boolean success : new boolean[] {true, false}) {
                var response = CodeResponse.reply(success, optional);
                Object code = response.get("code");
                String type = response.containsKey("code") ? code.getClass().getSimpleName() : "ABSENT";
                System.out.println((optional ? "MAY_OMIT" : "REQUIRED") + "|" + (success ? "SUCCESS" : "ERROR")
                        + "|" + type + "|" + code);
            }
        }
    }
}
"""
CODE_BAD = """package example;

enum Codes {
    ZERO("00000", "okay"),
    INVALID_NUMBER(1024, "wrong type"),
    INVALID_ZERO("A0000", "reserved"),
    WRONG_DIGITS("B０００１", "non-ASCII"),
    UNKNOWN_ORIGIN("F0002", "unknown origin"),
    APPROVED_ORIGIN("D0002", "registered extension"),
    CONCAT("B" + Names.ORDER_MISSING, "resolved concat");

    Codes(Object code, String detail) {}

    static class Names {
        static final String ORDER_MISSING = "0003";
    }
}
"""
CODE_GOOD = (CODE_BAD.replace('(1024,', '("A1024",').replace('"A0000"', '"A0001"')
             .replace('"B０００１"', '"B0001"').replace('"F0002"', '"C0002"'))
XML_BAD = """<error-codes>
    <code id="order" value="C001"/>
    <code id="released" type="int" value="101"/>
    <code id="failure">B1223</code>
</error-codes>
"""
SCHEMA_BAD = """<x:schema xmlns:x="http://www.w3.org/2001/XMLSchema">
    <x:simpleType name="ErrorCode">
        <x:restriction base="x:string">
            <x:enumeration value="X1234"/>
            <x:enumeration value="C9999"/>
        </x:restriction>
    </x:simpleType>
</x:schema>
"""
SCHEMA_GOOD = SCHEMA_BAD.replace("X1234", "A1234")


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    old = 'package example; enum OldCodes { UNCHANGED("B0000"); OldCodes(String code) {} }\n'
    write(repo, OLD, old)
    write(repo, RESPONSE, REPLY)
    write(repo, PROBE, HARNESS)
    base = commit(repo, "baseline error code conventions", 46)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD, "\n" + old)
    write(repo, ENUM, CODE_BAD)
    write(repo, RESPONSE, REPLY_BAD)
    write(repo, XML, XML_BAD)
    write(repo, SCHEMA, SCHEMA_BAD)
    write(repo, UNSELECTED, XML_BAD)
    write(repo, INVALID, "<error-codes>")
    write(repo, EXTERNAL, SCHEMA_GOOD.replace('base="x:string"', 'base="ext:CodeBase"')
          .replace('<x:schema ', '<x:schema xmlns:ext="urn:external-schema" '))
    write(repo, DYNAMIC, 'package example; enum RuntimeCodes { DYNAMIC(System.getenv("DEMO"));\n'
          'RuntimeCodes(String code) {} }\n')
    return base, commit(repo, "add invalid error declarations and response semantics", 47)


def verify_codes(app, binding, preview, record_batch, examples=None):
    initial = app.snapshot()
    module, environment, target = "app-web", "controlled-code-responses", "catalog-api"
    sources = [ENUM, OLD, DYNAMIC, XML, SCHEMA, EXTERNAL, INVALID]
    shape = dict(binding(SHAPE), parameters={"registryPaths": sources, "additionalSourcePrefixes": ["D"],
                                            "schemaTypeNames": ["ErrorCode"]})
    checked = dict(binding(SUCCESS), parameters={"evidenceSubject": RESPONSE, "evidenceEnvironment": environment,
                                               "evidenceTarget": target})
    for invalid in ({"registryPaths": []}, {"registryPaths": ["sample.txt"]},
                    {"registryPaths": sources, "additionalSourcePrefixes": ["AB"]}):
        rejected = preview(app, initial, [dict(shape, parameters=invalid)])
        require(rejected["conflicts"], rejected)
    bindings = [shape, checked]
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(initial, bindings)
    probe = JavaEvidenceProbe()

    def materials(revision):
        rows = probe.observe(app.repo, revision, (RESPONSE, PROBE), "example.CodeResponseProbe")
        artifact = "ci://code-response-fixture/" + revision
        policies = {}
        for index, row in enumerate(rows):
            policy, scenario, kind, raw = row.split("|")
            response = {} if kind == "ABSENT" else {"code": int(raw) if kind == "Integer" else raw}
            policies.setdefault(policy, []).append({"inputScenario": scenario, "outcome": "RESPONDED",
                                                    "responseRef": artifact + "/" + str(index + 1),
                                                    "observedResponse": response})
        return {policy: {"testCase": target, "codeField": "code", "jobId": "code-ci-" + revision[:12],
                         "artifact": artifact, "scenario": "code-response", "inputBoundary": "success versus rejection",
                         "assertion": "response code contract", "contractRef": "contract://code-response/" + policy,
                         "successCodePolicy": policy, "samples": samples} for policy, samples in policies.items()}

    def submit(material, revision=None, expected=201, token=None, **overrides):
        data = {"ruleId": SUCCESS, "ruleVersion": "1.7.0", "headSha": revision or app.head, "moduleKey": module,
                "subjectPath": RESPONSE, "environment": environment, "sourceRef": material["artifact"],
                "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material, **overrides}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **options)

    original = materials(app.base)
    introduced = materials(app.head)["REQUIRED"]
    submit(introduced, expected=400, ruleVersion="1.6.0")
    submit(introduced, expected=403, token=DEV)
    incomplete = submit(dict(introduced, samples=[]))
    optional = submit(original["MAY_OMIT"], app.base, environment="optional-code-example")
    baseline = submit(original["REQUIRED"], app.base)
    observed = submit(introduced)
    require([report["status"] for report in (incomplete, optional, baseline, observed)]
            == ["NOT_COVERED", "PASS", "PASS", "HIT"], [incomplete, optional, baseline, observed])
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 8,
            {"coverage": first["coverage"], "hits": fresh})
    found = {}
    for hit in fresh:
        found.setdefault(hit["subjectPath"], []).append(hit["evidence"][0]["startLine"])
    require({path: sorted(lines) for path, lines in found.items()} ==
            {ENUM: [5, 6, 7, 8], XML: [2, 3], SCHEMA: [4], RESPONSE: [1]}, found)
    require(any(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]), first["rawHits"])
    shape_coverage = {row["path"]: row["status"] for row in first["coverage"]
                      if row["ruleId"] == SHAPE and row["path"] is not None}
    require(shape_coverage.get(DYNAMIC) == shape_coverage.get(EXTERNAL) == "NOT_COVERED"
            and shape_coverage.get(INVALID) == "ERROR" and UNSELECTED not in shape_coverage, shape_coverage)
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    ids = {item["findingId"] for item in fresh}
    require(repeat["createdFindingCount"] == 0 and {item["findingId"] for item in repeat["newHits"]} == ids, repeat)
    write(app.repo, RESPONSE, REPLY + "\n// 已复核实际成功和错误响应。\n")
    commit(app.repo, "restore response before supplying new evidence", 48)
    uncovered = app.runtime(app.scan())
    evidence_id = next(item["findingId"] for item in fresh if item["ruleId"] == SUCCESS)
    require(uncovered["evidenceReviews"][0]["status"] == "NOT_COVERED"
            and app.call("/findings/" + evidence_id)["status"] != "RESOLVED", uncovered["coverage"])
    write(app.repo, ENUM, CODE_GOOD)
    write(app.repo, XML, XML_BAD.replace("C001", "C0001").replace('type="int" value="101"', 'value="B0101"'))
    write(app.repo, SCHEMA, SCHEMA_GOOD)
    fixed = commit(app.repo, "restore registered error code shapes", 49)
    accepted = submit(materials(fixed)["REQUIRED"], fixed)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and repaired["evidenceReviews"][0]["status"] == "PASS", repaired)
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    for item in findings:
        require(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]), item)
    record_batch(examples, "rule-executors-46-error-codes.json", trial, first, repeat, repaired, findings,
                 reports=[incomplete, optional, baseline, observed, accepted],
                 missingRecheck={key: uncovered[key] for key in ("runId", "headSha", "status", "coverage", "evidenceReviews")})
    print(json.dumps({"errorCodeRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "missingEvidenceRunId": uncovered["runId"], "fixedHeadSha": fixed, "resolvedCount": len(findings)}))
