"""用历史序列流和可变子对象验收对象兼容、复制证据。"""

from base64 import b64decode
from datetime import datetime, timezone
import hashlib
import json

from init import commit, git, write
from java_evidence_probe import JavaEvidenceProbe
from songshan_fixture import JAVA
from verify import DEV, REPO, require

SERIAL, COPY = ("SS-01-04-15", "SS-01-04-25")
RULES = (SERIAL, COPY)
SUBJECT = JAVA + "StoredAccount.java"
PROBE = "app-web/src/test/java/example/StoredAccountProbe.java"
CI_TOKEN = "demo-ci-object-evidence"
CI_ENVIRONMENT = {"PROCHECK_DEMO_CI_TOKEN": CI_TOKEN}
LEGACY_TAGS = "registered,migrated-audit"
OLD = """package example;

import java.io.Serializable;
import java.util.ArrayList;
import java.util.List;

class StoredAccount implements Serializable, Cloneable {
    private static final long serialVersionUID = 18014398509481985L;
    final String accountId;
    List<String> tags = new ArrayList<>(List.of("registered"));

    StoredAccount(String accountId) {
        this.accountId = accountId;
    }

    @Override
    public StoredAccount clone() throws CloneNotSupportedException {
        var copy = (StoredAccount) super.clone();
        copy.tags = new ArrayList<>(tags);
        return copy;
    }

    static StoredAccount migrateLegacy(String legacyId, List<String> legacyTags) {
        var migrated = new StoredAccount(legacyId);
        migrated.tags = new ArrayList<>(legacyTags);
        return migrated;
    }
}
"""
GOOD = OLD.replace("    final String accountId;", "    final String accountId;\n    String displayLabel;")
BAD = GOOD.replace("18014398509481985L", "18014398509481987L").replace("        copy.tags = new ArrayList<>(tags);\n", "")
HARNESS = """package example;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InvalidClassException;
import java.io.ObjectInputStream;
import java.io.ObjectOutputStream;
import java.io.ObjectStreamClass;
import java.util.Base64;
import java.util.List;

class StoredAccountProbe {
    public static void main(String[] args) throws Exception {
        long uid = ObjectStreamClass.lookup(StoredAccount.class).getSerialVersionUID();
        var original = new StoredAccount("legacy-account");
        if (args.length == 0) {
            original.tags.add("migrated-audit");
            var buffer = new ByteArrayOutputStream();
            try (var output = new ObjectOutputStream(buffer)) {
                output.writeObject(original);
            }
            System.out.println(uid + "|" + Base64.getEncoder().encodeToString(buffer.toByteArray()));
            return;
        }
        byte[] fixture = Base64.getDecoder().decode(args[0]);
        try (var input = new ObjectInputStream(new ByteArrayInputStream(fixture))) {
            var saved = (StoredAccount) input.readObject();
            System.out.println("READ|" + uid + "|" + saved.accountId + "|" + String.join(",", saved.tags));
        } catch (InvalidClassException expected) {
            System.out.println("UID_REJECTED|" + uid + "||");
        }
        var copied = original.clone();
        String originalBefore = original.tags.toString();
        String copyBefore = copied.tags.toString();
        copied.tags.add("renewed");
        System.out.println("COPY|tags|" + originalBefore + "|" + copyBefore + "|" + original.tags + "|"
                + copied.tags + "|" + (original.tags == copied.tags));
        System.out.println("IMMUTABLE|accountId|" + original.accountId + "|" + copied.accountId + "|"
                + (original.accountId == copied.accountId));
        if (args.length > 2) {
            var migrated = StoredAccount.migrateLegacy(args[1], List.of(args[2].split(",")));
            System.out.println("MIGRATED|" + migrated.accountId + "|" + String.join(",", migrated.tags));
        }
    }
}
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, PROBE, HARNESS)
    write(repo, SUBJECT, OLD)
    base = commit(repo, "release a serializable account with isolated copy", 40)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, BAD)
    return base, commit(repo, "change UID for compatible field and use shallow clone", 41)


def verify_objects(app, binding, preview, record_batch, examples=None):
    module, environment, target = "app-web", "controlled-jdk-object-ci", "account-store-and-copy"
    initial = app.snapshot()
    bindings = [dict(binding(rule), parameters={"evidenceSubject": SUBJECT, "evidenceEnvironment": environment,
                                               "evidenceTarget": target}) for rule in RULES]
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(initial, bindings)
    probe = JavaEvidenceProbe()

    def observe(revision, *args):
        return probe.observe(app.repo, revision, (SUBJECT, PROBE), "example.StoredAccountProbe", *args)

    archive = observe(app.base)
    released_uid, encoded = archive[0].split("|")
    digest = hashlib.sha256(b64decode(encoded, validate=True)).hexdigest()

    def materials(revision, *migrate):
        rows = observe(revision, encoded, *migrate)
        outcome, uid, account, historical_tags = rows[0].split("|")
        _, field, before, copy_before, after, copy_after, same_tags = rows[1].split("|")
        _, shared_field, original_value, copy_value, same_value = rows[2].split("|")
        artifact = "ci://object-fixture/" + revision
        common = {"testCase": target, "jobId": "object-fixture-" + revision[:12], "artifact": artifact,
                  "jdkVersion": probe.version, "scenario": "published-account",
                  "inputBoundary": "historical archive and mutable tags", "assertion": "read and copy contract",
                  "executed": True}
        sample = {"publishedVersion": "account-v1", "sampleRef": "ci://object-fixture/" + app.base + "/account.bin",
                  "sha256": digest, "releasedUid": released_uid, "readOutcome": outcome,
                  "requiredFieldsPreserved": account == "legacy-account" and historical_tags == LEGACY_TAGS}
        serial = dict(common, serializedClass="example.StoredAccount", releaseMatrixRef="release://account/v1",
                      upgradePolicy="COMPATIBLE", currentUid=uid, requiredPublishedVersions=["account-v1"],
                      samples=[sample])
        if migrate:
            stage, migrated_id, migrated_tags = rows[3].split("|")
            serial.update(upgradePolicy="APPROVED_MIGRATION", approvalRef="review://fixture/approve-account-v2",
                          samples=[dict(sample, migrationTestRef=artifact + "/migration",
                                        migrationPreservesFields=stage == "MIGRATED" and migrated_id == migrate[0]
                                        and migrated_tags == migrate[1])])
        copy = dict(common, copyOperation="CLONE", copyPolicyRef="contract://account/copy",
                    requiredFields=["tags", "accountId"], samples=[
                        {"fieldPath": field, "ownership": "ISOLATED_MUTABLE", "observationRef": artifact + "/tags",
                         "originalBefore": before, "copyBefore": copy_before, "originalAfter": after,
                         "copyAfter": copy_after, "sameReference": same_tags == "true",
                         "mutationObserved": copy_before != copy_after},
                        {"fieldPath": shared_field, "ownership": "SHARED_IMMUTABLE",
                         "observationRef": artifact + "/accountId", "immutabilityRef": "type://java.lang.String",
                         "originalBefore": original_value, "copyBefore": copy_value, "sameReference": same_value == "true"},
                    ])
        return {SERIAL: serial, COPY: copy, "readFields": (account, historical_tags)}

    def submit(rule, material, revision=None, expected=201, token=None, **overrides):
        data = {"ruleId": rule, "ruleVersion": "1.7.0", "headSha": revision or app.head, "moduleKey": module,
                "subjectPath": SUBJECT, "environment": environment, "sourceRef": material["artifact"],
                "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material, **overrides}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **options)

    def statuses(run):
        return {review["ruleId"]: review["status"] for review in run["evidenceReviews"]}

    historical = materials(app.base)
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
    migrated = materials(app.head, *historical["readFields"])[SERIAL]
    submit(SERIAL, migrated, environment="approved-migration-fixture", token=CI_TOKEN, expected=403)
    approved = submit(SERIAL, migrated, environment="approved-migration-fixture")
    missing_approval = submit(SERIAL, {key: value for key, value in migrated.items() if key != "approvalRef"},
                              environment="missing-approval-fixture")
    require(approved["status"] == "PASS" and missing_approval["status"] == "NOT_COVERED",
            [approved, missing_approval])
    baseline = [submit(rule, historical[rule], app.base, token=CI_TOKEN) for rule in RULES]
    failures = [submit(rule, introduced[rule]) for rule in RULES]
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 2
            and statuses(first) == dict.fromkeys(RULES, "HIT"), first["evidenceReviews"])
    ids = {item["findingId"] for item in first["newHits"]}
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and {item["findingId"] for item in repeat["newHits"]} == ids, repeat)
    write(app.repo, SUBJECT, GOOD)
    fixed = commit(app.repo, "retain release UID and isolate mutable tags", 42)
    uncovered = app.runtime(app.scan())
    require(statuses(uncovered) == dict.fromkeys(RULES, "NOT_COVERED")
            and all(app.call("/findings/" + item)["status"] != "RESOLVED" for item in ids), uncovered["coverage"])
    fixed_material = materials(fixed)
    accepted = [submit(rule, fixed_material[rule], fixed, token=CI_TOKEN) for rule in RULES]
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and statuses(repaired) == dict.fromkeys(RULES, "PASS"), repaired["evidenceReviews"])
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-44-object-contracts.json", trial, first, repeat, repaired, findings,
                 reports=[*gaps, approved, missing_approval, *baseline, *failures, *accepted],
                 missingRecheck={key: uncovered[key] for key in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"objectContractRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": len(findings)}))
