"""验收生效的日志留存、扩展文件名及重复输出证据。"""

from datetime import datetime, timedelta, timezone
import json

from init import commit, git, write
from verify import DEV, REPO, require

RETENTION, EXTENSION, DUPLICATES = ("SS-02-03-02", "SS-02-03-04", "SS-02-03-07")
RULES = (RETENTION, EXTENSION, DUPLICATES)
SUBJECT = "app-web/ops/logging.properties"


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, SUBJECT, "retention=15\narchiveDate=yyyy-MM-dd\nadditivity=false\n")
    base = commit(repo, "baseline logging operational evidence", 40)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, "retention=14\narchiveDate=MM-dd-yyyy\nadditivity=true\n")
    return base, commit(repo, "change logging configuration", 41)


def evidence(app, binding, preview, record_batch, examples=None):
    environment = "controlled-logging"
    target = "orders-logs"
    bindings = [dict(binding(rule), parameters={"evidenceSubject": SUBJECT, "evidenceEnvironment": environment,
                                               "evidenceTarget": target}) for rule in RULES]
    initial = app.snapshot()
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 3, trial)
    release = app.publish(initial, bindings)
    now = datetime.now(timezone.utc)
    collected = (now - timedelta(minutes=30)).isoformat()
    expiry = (now + timedelta(hours=1)).isoformat()
    inventory = {"logScope": target, "configurationRef": "archive://fixture/effective-log-config",
                 "observationMethod": "LIVE", "inventoryRef": "archive://fixture/log-files",
                 "inventoryComplete": True, "applicationName": "orders"}
    retention = dict(inventory, activeFileName="orders.log", activeDirectory="/home/admin/orders/logs/",
                     observedRetentionDays=15, archiveFileNames=["orders.log.2026-12-01"])
    extension = dict(inventory, registeredTypesRef="policy://fixture/log-types", registeredTypes=["access", "monitor"],
                     files=[{"fileName": "orders_access_gateway.log", "logType": "access", "logName": "gateway"}])
    delivery = {"destinationKey": "orders-file", "recordRef": "archive://fixture/record1", "eventId": "fixture-event"}
    another = dict(delivery, recordRef="archive://fixture/record2")
    duplicate = {"logScope": target, "effectiveLoggerGraphRef": "archive://fixture/log-graph",
                 "controlledEventRef": "archive://fixture/log-event", "eventId": "fixture-event",
                 "singleEmissionVerified": True, "observationsComplete": True, "additivityEnabled": False,
                 "deliveries": [delivery]}
    baseline = dict(zip(RULES, (retention, extension, duplicate)))
    broken = {RETENTION: dict(retention, observedRetentionDays=14, archiveFileNames=["orders.log.12-01-2026"]),
              EXTENSION: dict(extension, files=[dict(extension["files"][0], fileName="orders_gateway.log")]),
              DUPLICATES: dict(duplicate, additivityEnabled=True, deliveries=[delivery, another])}
    ambiguous = {RETENTION: dict(retention, observationMethod="CONFIGURATION_ONLY"),
                 EXTENSION: dict(extension, observationMethod="CONFIGURATION_ONLY"),
                 DUPLICATES: dict(duplicate, singleEmissionVerified=False)}

    def submit(rule, material, sha=None, expected=201, token=None, **changes):
        request = {"ruleId": rule, "ruleVersion": "1.7.0", "moduleKey": "app-web", "headSha": sha or app.head,
                   "subjectPath": SUBJECT, "environment": environment, "sourceRef": "archive://fixture/" + rule,
                   "collectedAt": collected, "validUntil": expiry, "material": material, **changes}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=request, **options)

    def decisions(run):
        return {row["ruleId"]: row["status"] for row in run["evidenceReviews"]}

    missing = app.runtime(app.scan())
    require(decisions(missing) == dict.fromkeys(RULES, "NOT_COVERED"), missing["coverage"])
    for rule in RULES:
        submit(rule, baseline[rule], expected=400, ruleVersion="1.6.0")
        submit(rule, baseline[rule], expected=403, token=DEV)
    submit(DUPLICATES, dict(duplicate, deliveries=[delivery, delivery]), expected=400)
    variants = [submit(rule, ambiguous[rule]) for rule in RULES]
    uncertain = app.runtime(app.scan())
    require(decisions(uncertain) == dict.fromkeys(RULES, "NOT_COVERED"), uncertain["coverage"])
    originals = [submit(rule, baseline[rule], app.base) for rule in RULES]
    failed = [submit(rule, broken[rule]) for rule in RULES]
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and decisions(first) == dict.fromkeys(RULES, "HIT")
            and first["createdFindingCount"] == 3 and {hit["ruleId"] for hit in first["newHits"]} == set(RULES), first)
    ids = {hit["findingId"] for hit in first["newHits"]}
    rescan = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(rescan["createdFindingCount"] == 0 and {hit["findingId"] for hit in rescan["newHits"]} == ids, rescan)
    write(app.repo, SUBJECT, "retention=15\narchiveDate=yyyy-MM-dd\nadditivity=false\nappender=unique-file\n")
    fixed = commit(app.repo, "restore effective logging contract", 42)
    pending = app.runtime(app.scan())
    require(decisions(pending) == dict.fromkeys(RULES, "NOT_COVERED")
            and all(app.call("/findings/" + finding)["status"] != "RESOLVED" for finding in ids), pending["coverage"])
    approved_directory = dict(retention, activeDirectory="/var/log/orders", directoryApprovalRef="ops://fixture/log-location")
    separate_delivery = dict(another, destinationKey="orders-analytics")
    separate_targets = dict(duplicate, additivityEnabled=True, distinctDestinationsRef="ops://fixture/intentional-targets",
                            deliveries=[delivery, separate_delivery])
    accepted = [submit(RETENTION, approved_directory, fixed), submit(EXTENSION, extension, fixed),
                submit(DUPLICATES, separate_targets, fixed)]
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and repaired["status"] == "COMPLETE"
            and decisions(repaired) == dict.fromkeys(RULES, "PASS"), repaired["coverage"])
    findings = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == repaired["runId"]
                        for row in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-23-logging-evidence.json", trial, first, rescan, repaired, findings,
                 reports=[*variants, *originals, *failed, *accepted],
                 missingRecheckRun={k: pending[k] for k in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"loggingRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": rescan["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": repaired["headSha"],
                      "resolvedFindings": sorted(ids)}))
