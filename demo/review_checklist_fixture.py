"""用固定 Git 提交验收每条登记的人工评审清单。"""

from datetime import datetime, timedelta, timezone
import json

from init import commit, git, write
from songshan_review_checklists import REVIEW_CHECKLISTS
from verify import DEV, REPO, require

TEST_REVIEW = "app-web/src/test/java/example/ReviewSubject.java"
LIBRARY_REVIEW = "app-web/release/library-review.md"


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, TEST_REVIEW, "package example; class ReviewSubject { int candidate = 1; }\n")
    write(repo, LIBRARY_REVIEW, "# Library dependency review\n\nOriginal release scope.\n")
    base = commit(repo, "baseline reviewed design and library", 7)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, TEST_REVIEW, "package example; class ReviewSubject { int candidate = 2; }\n")
    write(repo, LIBRARY_REVIEW, "# Library dependency review\n\nCandidate release scope.\n")
    return base, commit(repo, "change test design and library evidence", 8)


def review_checklists(app, binding, preview, record_batch, examples=None):
    rules = list(REVIEW_CHECKLISTS)
    environment = "review-design"
    scope = "reviewed-change"
    subjects = {rule: TEST_REVIEW if rule.startswith("SS-03") else LIBRARY_REVIEW for rule in rules}
    original = app.snapshot()
    bindings = [dict(binding(rule), parameters={"evidenceSubject": subjects[rule], "evidenceEnvironment": environment,
                                               "evidenceTarget": scope}) for rule in rules]
    trial = preview(app, original, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == len(rules), trial)
    for definition in trial["rules"]:
        rule = definition["ruleId"]
        require(definition["reviewChecklist"] == REVIEW_CHECKLISTS[rule], definition)
    release = app.publish(original, bindings)
    stamp = datetime.now(timezone.utc)

    def submit(rule, observations, head=None, expected=201, **properties):
        token = properties.pop("token", None)
        request = {"ruleId": rule, "ruleVersion": "1.7.0", "moduleKey": "app-web", "headSha": head or app.head,
                   "subjectPath": subjects[rule], "environment": environment, "sourceRef": "review://fixture/" + rule,
                   "collectedAt": (stamp - timedelta(minutes=10)).isoformat(),
                   "material": {"reviewScope": scope, "reviewRef": "review://fixture/verdict",
                                "observations": observations}, **properties}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=request, **options)

    def valid_observations(rule):
        return [{"criterionId": criterion["criterionId"], "decision": "SATISFIED",
                 "reference": "archive://fixture/" + criterion["criterionId"],
                 "observedFact": "评审记录已对应具体材料。"} for criterion in REVIEW_CHECKLISTS[rule]]

    def decisions(run):
        return {row["ruleId"]: row["status"] for row in run["evidenceReviews"]}

    missing = app.runtime(app.scan())
    require(decisions(missing) == dict.fromkeys(rules, "NOT_COVERED"), missing["coverage"])
    for rule in rules:
        submit(rule, valid_observations(rule), expected=400, ruleVersion="1.6.0")
    try_rule = rules[0]
    observations = valid_observations(try_rule)
    submit(try_rule, observations, expected=403, token=DEV)
    submit(try_rule, [dict(observations[0], criterionId="unknown")], expected=400)
    submit(try_rule, [observations[0], observations[0]], expected=400)
    submit(try_rule, [dict(observations[0], decision="APPROVED_EXCEPTION", approvalRef="review://not-registered")],
           expected=400)
    expired = submit(try_rule, observations, validUntil=(stamp - timedelta(minutes=3)).isoformat())
    require(expired["status"] == "PASS", expired)
    incomplete = []
    for rule in rules:
        item = valid_observations(rule)[0]
        incomplete.append(submit(rule, [dict(item, decision="INSUFFICIENT", observedFact="评审材料缺失")]))
    uncovered = app.runtime(app.scan())
    require(decisions(uncovered) == dict.fromkeys(rules, "NOT_COVERED") and not uncovered["newHits"],
            uncovered["coverage"])

    baseline = [submit(rule, valid_observations(rule), app.base) for rule in rules]
    failures = []
    for rule in rules:
        observations = valid_observations(rule)
        observations[0] = dict(observations[0], decision="VIOLATED", observedFact="评审确认该判项的观察不符合要求。")
        failures.append(submit(rule, observations))
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == len(rules)
            and decisions(first) == dict.fromkeys(rules, "HIT"), first)
    ids = {hit["findingId"] for hit in first["newHits"]}
    require({hit["ruleId"] for hit in first["newHits"]} == set(rules), first["newHits"])
    require(all(any(report["evidenceId"] in hit["details"]["evidenceIds"] for report in failures
                    if report["ruleId"] == hit["ruleId"]) for hit in first["newHits"]), first["newHits"])
    rescan = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(rescan["createdFindingCount"] == 0 and {hit["findingId"] for hit in rescan["newHits"]} == ids, rescan)

    write(app.repo, TEST_REVIEW, "package example; class ReviewSubject { int verified = 3; }\n")
    write(app.repo, LIBRARY_REVIEW, "# Library dependency review\n\nApproved release scope.\n")
    fixed = commit(app.repo, "fix review criteria", 9)
    missing_recheck = app.runtime(app.scan())
    require(decisions(missing_recheck) == dict.fromkeys(rules, "NOT_COVERED")
            and all(app.call("/findings/" + finding)["status"] != "RESOLVED" for finding in ids), missing_recheck["coverage"])
    fixed_reports = []
    for rule in rules:
        observations = valid_observations(rule)
        if rule == "SS-03-01-13":
            observations[1] = dict(observations[1], decision="APPROVED_EXCEPTION",
                                   observedFact="研发及测试批准由专项验收覆盖场景。", approvalRef="review://scope-exception")
        fixed_reports.append(submit(rule, observations, fixed))
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and repaired["status"] == "COMPLETE"
            and decisions(repaired) == dict.fromkeys(rules, "PASS"), repaired["coverage"])
    histories = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == repaired["runId"]
                        for row in item["history"]) for item in histories), histories)
    record_batch(examples, "rule-executors-12-review-checklists.json", trial, first, rescan, repaired, histories,
                 incompleteRun={k: uncovered[k] for k in ("runId", "headSha", "status", "evidenceReviews")},
                 missingRecheckRun={k: missing_recheck[k] for k in ("runId", "headSha", "status", "evidenceReviews")},
                 reports=[expired, *incomplete, *baseline, *failures, *fixed_reports])
    print(json.dumps({"reviewChecklistRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": rescan["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": repaired["headSha"], "resolvedFindings": sorted(ids)}))
