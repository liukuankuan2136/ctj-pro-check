"""验证原始 Git 字节与实际编辑器设置的独立覆盖。"""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

from init import commit, git, write
from verify import DEV, REPO, require

RULE = "SS-01-03-10"
MODULE = "app-web"
SUBJECT = MODULE + "/.editorconfig"
MAIN = MODULE + "/src/main/java/format/"
NEW, INVALID, OLD = (MAIN + file for file in ("CurrentFormat.java", "InvalidFormat.java", "LegacyFormat.java"))


def write_bytes(repo, path, data):
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(data)


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    git(repo, "config", "core.autocrlf", "false")
    write(repo, ".gitattributes", "*.java -text\n")
    write(repo, SUBJECT, "root = true\n[*.java]\ncharset = utf-8\nend_of_line = lf\n")
    write(repo, NEW, "package format;\nfinal class CurrentFormat {}\n")
    write_bytes(repo, OLD, b"package format;\r\nfinal class LegacyFormat {}\n")
    base = commit(repo, "baseline stored text and editor configuration", 84)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, "root = true\n[*.java]\ncharset = utf-8\nend_of_line = crlf\n")
    write_bytes(repo, NEW, b"package format;\r\nfinal class CurrentFormat {}\n")
    write_bytes(repo, INVALID, b"package format;\nfinal class InvalidFormat { /* \xff */ }\n")
    write_bytes(repo, OLD, b"\npackage format;\r\nfinal class LegacyFormat {}\n")
    return base, commit(repo, "introduce line ending and encoding regressions", 85)


def verify_format(app, binding, preview, record_batch, examples=None):
    environment, target = "controlled-editor", "java-editor"
    previous = app.snapshot()
    bindings = [dict(binding(RULE), parameters={"evidenceSubject": SUBJECT,
                    "evidenceTarget": target, "evidenceEnvironment": environment})]
    trial = preview(app, previous, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 1, trial)
    release = app.publish(previous, bindings)
    now = datetime.now(timezone.utc)
    sample = {"path": NEW, "savedBytesRef": "artifact://editor/java-save",
              "utf8Valid": True, "observedLineEnding": "LF"}
    valid = {"editorProfile": target, "scopeRef": "profile://java-editor/settings",
             "policyRef": "git:app-web/.editorconfig", "liveSettingsObserved": True,
             "editorVersion": "controlled-demo-1", "effectiveSettingsRef": "capture://editor/project",
             "configurationSource": "EDITORCONFIG", "editorConfigRef": "git:app-web/.editorconfig",
             "effectiveEncoding": "UTF-8", "effectiveLineEnding": "LF", "savedSamples": [sample],
             "representativeFilesVerified": True}
    wrong = dict(valid, effectiveLineEnding="CRLF",
                 savedSamples=[dict(sample, observedLineEnding="MIXED")])

    def submit(material, revision=None, expected=201, token=None, **overrides):
        data = {"ruleId": RULE, "ruleVersion": "1.7.0", "headSha": revision or app.head, "moduleKey": MODULE,
                "subjectPath": SUBJECT, "environment": environment, "sourceRef": "capture://fixture-editor",
                "collectedAt": (now - timedelta(minutes=1)).isoformat(),
                "validUntil": (now + timedelta(hours=1)).isoformat(), "material": material, **overrides}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **options)

    submit(valid, expected=400, ruleVersion="1.6.0")
    submit(valid, expected=403, token=DEV)
    insufficient = submit(dict(valid, liveSettingsObserved=False))
    require(insufficient["status"] == "NOT_COVERED", insufficient)
    base_proof = submit(valid, app.base)
    failed = submit(wrong)
    first = app.runtime(app.scan())
    fresh = first["newHits"]
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 3
            and {hit["subjectPath"] for hit in fresh} == {NEW, INVALID, SUBJECT}, fresh)
    mixed = next(hit for hit in fresh if hit["subjectPath"] == NEW)
    require(mixed["details"]["crlfCount"] == 1 and mixed["details"]["bareCrCount"] == 0
            and mixed["details"]["rawByteSha256"] == sha256((app.repo / NEW).read_bytes()).hexdigest(), mixed)
    require(sum(hit["subjectPath"] == OLD and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 1, first["rawHits"])
    ids = {hit["findingId"] for hit in fresh}
    again = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(again["createdFindingCount"] == 0 and {hit["findingId"] for hit in again["newHits"]} == ids, again)

    write(app.repo, SUBJECT, "root = true\n[*.java]\ncharset = utf-8\nend_of_line = lf\n# proof pending\n")
    commit(app.repo, "change editor policy without acquiring live settings", 86)
    gap = app.runtime(app.scan())
    require(gap["evidenceReviews"][0]["status"] == "NOT_COVERED"
            and all(app.call("/findings/" + item)["status"] != "RESOLVED" for item in ids), gap["evidenceReviews"])
    write(app.repo, NEW, "package format;\nfinal class CurrentFormat { }\n")
    write(app.repo, INVALID, "package format;\nfinal class InvalidFormat { /* 已修复 */ }\n")
    fixed = commit(app.repo, "normalize raw blobs and verify effective editor settings", 87)
    accepted = submit(valid, fixed)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and repaired["evidenceReviews"][0]["status"] == "PASS", repaired)
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    write_bytes(app.repo, OLD, b"\npackage format;\r\nfinal class LegacyFormat {}\r\n")
    commit(app.repo, "increase the existing CRLF extent", 88)
    expanded = app.runtime(app.scan())
    require(expanded["createdFindingCount"] == 1 and len(expanded["newHits"]) == 1
            and expanded["newHits"][0]["subjectPath"] == OLD
            and expanded["newHits"][0]["details"]["crlfCount"] == 2, expanded["newHits"])
    record_batch(examples, "rule-executors-37-editor-format.json", trial, first, again, repaired, findings,
                 reports=[insufficient, base_proof, failed, accepted],
                 missingRecheck={key: gap[key] for key in ("runId", "headSha", "evidenceReviews")},
                 expandedRun={key: expanded[key] for key in ("runId", "headSha", "snapshotId", "newHits")})
    print(json.dumps({"editorFormatRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": again["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": fixed,
                      "resolvedFindings": sorted(ids)}))
