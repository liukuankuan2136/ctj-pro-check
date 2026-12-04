"""用受控 HTTP 请求和局部业务计数验收输入与重复请求的证据。"""

from datetime import datetime, timezone
from http.client import HTTPConnection
import json
from threading import Lock
from time import monotonic_ns

from http_routing_fixture import Handler, MODULE, serve
from init import commit, git, write
from verify import DEV, REPO, require

VALIDATION = "SS-04-01-04"
REPLAY = "SS-04-01-08"
SUBJECT = MODULE + "/src/main/resources/request-contract.json"
ENVIRONMENT = "controlled-request-boundary"
VALID = {"title": "Draft", "count": 2, "state": "draft"}
INPUTS = {
    "valid-control": ("STATE", VALID),
    "required": ("REQUIRED", {"count": 2, "state": "draft"}),
    "type": ("TYPE", dict(VALID, count="two")),
    "length": ("LENGTH", dict(VALID, title="Synthetic long title")),
    "range": ("RANGE", dict(VALID, count=11)),
    "state": ("STATE", dict(VALID, state="archived")),
}


def bind_plan(repo, observation):
    write(repo, SUBJECT, json.dumps({"operation": "draft-creation", "observation": observation}, indent=2) + "\n")


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    bind_plan(repo, "baseline")
    base = commit(repo, "baseline test request behavior", 43)
    git(repo, "switch", "-qc", "demo/review")
    bind_plan(repo, "synthetic discrepant observations")
    return base, commit(repo, "attach synthetic boundary and replay observations", 44)


def observe(app, revision):
    operation = json.loads(git(app.repo, "show", f"{revision}:{SUBJECT}"))["operation"]
    counters = {}
    keys = {}
    locked = Lock()
    ref = "ci://request-boundary/" + revision

    class SafeDrafts(Handler):
        def do_GET(self):
            with locked:
                value = counters.get(self.headers["X-Test-Scope"], 0)
            self.reply(200, str(value).encode("ascii"))

        def do_POST(self):
            command = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            count = command.get("count")
            title = command.get("title")
            if (command.get("state") != "draft" or type(count) is not int or not 1 <= count <= 10
                    or not isinstance(title, str) or not 1 <= len(title) <= 12):
                self.reply(422, b"rejected by draft schema")
                return
            key = self.headers["X-Operation-Key"]
            scope = self.headers["X-Test-Scope"]
            with locked:
                admitted = keys.setdefault(scope, set())
                if key in admitted:
                    status = 200
                elif counters.get(scope, 0) >= 2:
                    status = 429
                else:
                    admitted.add(key)
                    counters[scope] = counters.get(scope, 0) + 1
                    status = 201
            self.reply(status, b"draft request observed")

    def client(port, scope, key=None, value=None):
        connection = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            headers = {"X-Test-Scope": scope}
            if value is not None:
                headers["X-Operation-Key"] = key
            connection.request("GET" if value is None else "POST", "/" + operation,
                               body=None if value is None else json.dumps(value), headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def count(port, scope):
        status, body = client(port, scope)
        require(status == 200, status)
        return int(body)

    input_cases = []
    replay_cases = []
    with serve(SafeDrafts) as port:
        for name, (_, request) in INPUTS.items():
            before = count(port, name)
            status, _ = client(port, name, "fixture-key", request)
            require(status in {201, 422}, status)
            input_cases.append({"case": name, "responseRef": ref + "/response/" + name,
                                "stateObservationRef": ref + "/state/" + name, "isolationVerified": True,
                                "observationComplete": True, "observedDecision": "ACCEPTED" if status == 201 else "REJECTED",
                                "effectsBefore": before, "effectsAfter": count(port, name)})
        for mode, operation_keys in (("REPLAY", ("same", "same", "same")), ("RATE_LIMIT", ("first", "second", "third"))):
            before = count(port, mode)
            started = monotonic_ns()
            statuses = [client(port, mode, key, VALID)[0] for key in operation_keys]
            elapsed = (monotonic_ns() - started) // 1_000_000
            require(statuses == ([201, 200, 200] if mode == "REPLAY" else [201, 201, 429]), statuses)
            replay_cases.append({"case": mode, "responseTraceRef": ref + "/response/" + mode,
                                 "stateObservationRef": ref + "/state/" + mode, "operationScopeRef": ref + "/operation/" + mode,
                                 "isolationVerified": True, "observationComplete": True, "samePolicyScope": True,
                                 "controlAccepted": statuses[0] == 201, "elapsedMs": elapsed, "attempts": len(statuses),
                                 "operationKeyCount": len(set(operation_keys)), "effectsBefore": before, "effectsAfter": count(port, mode),
                                 "observedLimitDecision": "REJECTED" if statuses[-1] == 429 else None})
    return {VALIDATION: {"runRef": ref + "/schema", "cases": input_cases}, REPLAY: {"runRef": ref + "/repeat", "cases": replay_cases}}


def verify_request_boundary(app, binding, preview, record_batch, examples=None):
    configured = [dict(binding(rule, module=MODULE), parameters={"evidenceSubject": SUBJECT, "evidenceTarget": "draft-creation",
                       "evidenceEnvironment": ENVIRONMENT}) for rule in (VALIDATION, REPLAY)]
    previous = app.snapshot()
    trial = preview(app, previous, configured)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(previous, configured)
    baseline = observe(app, app.base)

    def material(rule, revision, current):
        ref = current[rule]["runRef"]
        record = {"testCase": "draft-creation", "artifact": ref, "jobId": "boundary-" + revision[:12],
                  "scenario": "isolated synthetic drafts", "inputBoundary": "draft state and repeated saves",
                  "assertion": "actual responses and draft count", "operationContractRef": "contract://fixture/draft-creation",
                  "baseline": baseline[rule], "current": current[rule]}
        if rule == VALIDATION:
            record.update(schemaRef="contract://fixture/draft-schema", boundaryRef="contract://fixture/draft-input",
                          validationDimensions=sorted({dimension for dimension, _ in INPUTS.values()}),
                          caseContracts=[{"case": case, "dimension": dimension,
                                          "expectedDecision": "ACCEPTED" if case == "valid-control" else "REJECTED",
                                          "expectedEffects": int(case == "valid-control")} for case, (dimension, _) in INPUTS.items()])
        else:
            record.update(resourceOperationRef="contract://fixture/create-one-draft", deduplicationKeyRef="contract://fixture/operation-key",
                          replayWindowMs=60000, hasRateLimit=True, rateWindowMs=60000, maximumEffects=2,
                          rateScopeRef="contract://fixture/per-draft-scope", expectedLimitDecision="REJECTED")
        return record

    def submit(rule, revision, report, expected=201, token=None, **overrides):
        data = {"ruleId": rule, "ruleVersion": "1.7.0", "headSha": revision, "comparisonBaseSha": app.base,
                "moduleKey": MODULE, "subjectPath": SUBJECT, "environment": ENVIRONMENT, "sourceRef": report["artifact"],
                "collectedAt": datetime.now(timezone.utc).isoformat(), "material": report, **overrides}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **options)

    def scan():
        return app.runtime(app.scan())

    def statuses(run):
        return {item["ruleId"]: item["status"] for item in run["evidenceReviews"]}

    current = observe(app, app.head)
    # 失败用例是明确标记的合成观察数据，测试端点始终执行完整的校验和幂等控制。
    for rule in (VALIDATION, REPLAY):
        current[rule]["runRef"] = "fixture://synthetic-discrepancy/" + rule
    case = current[VALIDATION]["cases"][4]
    require(case["case"] == "range", case)
    case.update(observedDecision="ACCEPTED", effectsAfter=1, responseRef="fixture://synthetic-discrepancy/range")
    repeated = current[REPLAY]["cases"][0]
    repeated.update(effectsAfter=2, responseTraceRef="fixture://synthetic-discrepancy/replay")
    reports = {}
    rejected = []
    for rule in (VALIDATION, REPLAY):
        reports[rule] = material(rule, app.head, current)
        submit(rule, app.head, reports[rule], expected=400, ruleVersion="1.6.0")
        submit(rule, app.head, reports[rule], expected=403, token=DEV)
        rejected.append(submit(rule, app.head, reports[rule], comparisonBaseSha="0" * 40))
    missing = scan()
    require(statuses(missing) == dict.fromkeys((VALIDATION, REPLAY), "NOT_COVERED") and not missing["newHits"], missing)
    failures = [submit(rule, app.head, reports[rule]) for rule in (VALIDATION, REPLAY)]
    first = scan()
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 2
            and statuses(first) == dict.fromkeys((VALIDATION, REPLAY), "HIT"), first)
    ids = {entry["findingId"] for entry in first["newHits"]}
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and {entry["findingId"] for entry in repeat["newHits"]} == ids, repeat)

    bind_plan(app.repo, "observed compliant test results")
    fixed = commit(app.repo, "attach current validation and idempotency observations", 45)
    actual = observe(app, fixed)
    incomplete = []
    for rule in (VALIDATION, REPLAY):
        proof = material(rule, fixed, actual)
        partial = dict(proof, current=dict(proof["current"], cases=proof["current"]["cases"][:-1]))
        incomplete.append(submit(rule, fixed, partial))
    uncovered = scan()
    require(statuses(uncovered) == dict.fromkeys((VALIDATION, REPLAY), "NOT_COVERED")
            and all(app.call("/findings/" + id_)["status"] != "RESOLVED" for id_ in ids), uncovered)
    corrected = [submit(rule, fixed, material(rule, fixed, actual)) for rule in (VALIDATION, REPLAY)]
    repaired = scan()
    closed = [app.call("/findings/" + id_) for id_ in sorted(ids)]
    require(repaired["snapshotId"] == release["snapshotId"] and not repaired["rawHits"]
            and statuses(repaired) == dict.fromkeys((VALIDATION, REPLAY), "PASS")
            and all(row["status"] == "RESOLVED" and row["resolvedRunId"] == repaired["runId"] for row in closed), (repaired, closed))
    record_batch(examples, "rule-executors-61-request-boundaries.json", trial, first, repeat, repaired, closed,
                 reports=[*rejected, *failures, *incomplete, *corrected], missingObservationRun=uncovered["runId"])
    print(json.dumps({"requestBoundaryRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": len(closed)}))
