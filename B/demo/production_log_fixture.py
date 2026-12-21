"""验证敏感日志留存与生产级别、日志量证据。"""

from datetime import datetime, timedelta, timezone
import json

from init import commit, git, write
from verify import DEV, REPO, require

ARCHIVE, VOLUME = ("SS-02-03-03", "SS-02-03-11")
RULES = (ARCHIVE, VOLUME)
MODULE = "app-web"
SUBJECT = MODULE + "/src/main/resources/logback.xml"


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, SUBJECT, '<configuration><root level="INFO"/></configuration>\n')
    base = commit(repo, "baseline audit retention and production level", 65)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, '<configuration><root level="DEBUG"/></configuration>\n')
    return base, commit(repo, "change effective production logging plan", 66)


def verify_production_logs(app, binding, preview, record_batch, examples=None):
    environment, target = "controlled-production-observation", "orders-audit-log"
    bindings = [dict(binding(rule, module=MODULE), parameters={"evidenceSubject": SUBJECT,
                     "evidenceEnvironment": environment, "evidenceTarget": target}) for rule in RULES]
    previous = app.snapshot()
    trial = preview(app, previous, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(previous, bindings)
    now = datetime.now(timezone.utc)
    shared = {"logScope": target, "observationMethod": "LIVE"}
    copy = {"nodeKey": "archive-remote", "backupRef": "audit://backups/host-remote",
            "verifiedCompleteCopy": True, "restoreOutcome": "PASSED", "restoreRef": "audit://restore/remote"}
    archive = dict(shared, operationsPolicyRef="policy://security/classified-logging", applicabilityConfirmed=True,
                   classifiedScopeRef="policy://security/orders-audit", inventoryRef="audit://retention/orders",
                   archiveWindowVerified=True, policyRetentionMonths=6, policyTimeZone="Asia/Shanghai",
                   archiveObservedThrough="2026-11-30T08:00:00Z", oldestContinuousArchive="2026-05-30T08:00:00Z",
                   primaryArchiveNode="archive-primary", backupInventoryRef="audit://backup-topology/orders",
                   backupCopies=[copy], backupTopologyComplete=True, accessControlObserved=True,
                   accessControlRef="audit://permissions/archive-orders", accessMatchesPolicy=True)
    temporary = {"changeRef": "change://orders/warn-probe", "ownerRef": "team://orders/maintainer",
                 "removalDueAt": "2026-11-30T06:30:00Z", "sampleBytes": 500, "approvedSampleBytes": 500,
                 "removalVerified": True, "removalVerificationRef": "audit://logging/removal"}
    volume = dict(shared, effectiveLevelsRef="audit://logging/effective-root", productionScopeConfirmed=True,
                  samplingRef="audit://logging/representative-hour", diskBudgetRef="policy://ops/logging-bytes",
                  infoPolicyRef="policy://ops/info-samples", debugEvents=0, sampleBytes=10_000, budgetSampleBytes=10_000,
                  infoSelectionRespected=True, sampleEndedAt="2026-11-30T08:00:00Z", temporaryWarn=[temporary],
                  samplesComplete=True, effectiveDebugEnabled=False)
    baseline = {ARCHIVE: archive, VOLUME: volume}
    broken = {ARCHIVE: dict(archive, oldestContinuousArchive="2026-05-30T08:00:01Z",
                            backupCopies=[dict(copy, nodeKey="archive-primary")]),
              VOLUME: dict(volume, debugEvents=2, effectiveDebugEnabled=True,
                           temporaryWarn=[dict(temporary, removalVerified=False, observedStillActive=True,
                                               continuedObservationRef="audit://logging/expired-warn")])}
    gaps = {ARCHIVE: dict(archive, backupCopies=[dict(copy, restoreOutcome="MISSING")]),
            VOLUME: dict(volume, temporaryWarn=[dict(temporary, removalVerified=False)])}

    def submit(rule, material, revision=None, expected=201, token=None, **overrides):
        data = {"ruleId": rule, "ruleVersion": "1.7.0", "headSha": revision or app.head, "moduleKey": MODULE,
                "subjectPath": SUBJECT, "environment": environment, "sourceRef": "audit://fixture/" + rule,
                "collectedAt": (now - timedelta(minutes=2)).isoformat(), "validUntil": (now + timedelta(hours=1)).isoformat(),
                "material": material, **overrides}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **options)

    def statuses(run):
        return {review["ruleId"]: review["status"] for review in run["evidenceReviews"]}

    for rule in RULES:
        submit(rule, baseline[rule], expected=400, ruleVersion="1.6.0")
        submit(rule, baseline[rule], expected=403, token=DEV)
    deficient = [submit(rule, gaps[rule]) for rule in RULES]
    without = app.runtime(app.scan())
    require(statuses(without) == dict.fromkeys(RULES, "NOT_COVERED"), without["evidenceReviews"])
    variants = [
        submit(ARCHIVE, dict(archive, policyRetentionMonths=7), environment="sandbox-report"),
        submit(VOLUME, dict(volume, sampleBytes=10_001), environment="sandbox-report"),
    ]
    require(all(report["status"] == "HIT" for report in variants), variants)
    original = [submit(rule, baseline[rule], app.base) for rule in RULES]
    reports = [submit(rule, broken[rule]) for rule in RULES]
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 2
            and statuses(first) == dict.fromkeys(RULES, "HIT"), first["evidenceReviews"])
    ids = {hit["findingId"] for hit in first["newHits"]}
    again = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(again["createdFindingCount"] == 0 and {hit["findingId"] for hit in again["newHits"]} == ids, again)
    write(app.repo, SUBJECT, '<configuration><root level="INFO"/><!-- audit retention verified --></configuration>\n')
    fixed = commit(app.repo, "restore timestamped audit and production limits", 67)
    uncovered = app.runtime(app.scan())
    require(statuses(uncovered) == dict.fromkeys(RULES, "NOT_COVERED")
            and all(app.call("/findings/" + item)["status"] != "RESOLVED" for item in ids), uncovered["evidenceReviews"])
    accepted = [submit(rule, baseline[rule], fixed) for rule in RULES]
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and statuses(repaired) == dict.fromkeys(RULES, "PASS"), repaired["evidenceReviews"])
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-31-production-log-evidence.json", trial, first, again, repaired, findings,
                 reports=[*deficient, *variants, *original, *reports, *accepted],
                 missingRecheck={k: uncovered[k] for k in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"productionLogRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": again["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": fixed,
                      "resolvedFindings": sorted(ids)}))
