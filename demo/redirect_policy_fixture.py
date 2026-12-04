"""用本地安全响应和合成观察记录验收外部跳转策略。"""

from datetime import datetime, timezone
from http.client import HTTPSConnection
import json
import socket
from urllib.parse import urljoin, urlsplit

from http_routing_fixture import Handler, MODULE, OWNER, PUBLIC_HOST, proxy_context, serve
from init import commit, git, write
from verify import DEV, REPO, require

RULE = "SS-04-01-07"
SUBJECT = MODULE + "/src/main/resources/redirect-policy.json"
TARGET = "target-policy:managed-documents"
ENVIRONMENT = "controlled-redirect-policy"
ORIGIN = "https://" + PUBLIC_HOST
DEFAULT = ORIGIN + "/home"
ALLOWED = ORIGIN + "/guide/install"
OUTSIDE = ORIGIN + "/guide-old/install"
CASES = {"allowed": ALLOWED, "path-boundary": OUTSIDE, "host-boundary": "https://elsewhere.fixture.test/guide/install",
         "protocol-boundary": "http://" + PUBLIC_HOST + "/guide/install"}


def write_plan(repo, observation):
    write(repo, SUBJECT, json.dumps({"policy": "approved-documents", "observedScenario": observation}, indent=2) + "\n")


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write_plan(repo, "restricted")
    base = commit(repo, "baseline restricted redirect observations", 40)
    git(repo, "switch", "-qc", "demo/review")
    write_plan(repo, "synthetic policy discrepancy")
    return base, commit(repo, "attach synthetic out-of-policy redirect observation", 41)


def observe(tls, revision):
    server_tls, client_tls = tls
    ref = "ci://redirect-policy/" + revision

    class SafeRoutes(Handler):
        def do_GET(self):
            outcomes = {"/test/allowed": (302, ALLOWED), "/test/path-boundary": (403, None),
                        "/test/host-boundary": (302, "/home"), "/test/protocol-boundary": (400, None),
                        "/guide/install": (200, None), "/home": (200, None)}
            status, location = outcomes.get(self.path, (404, None))
            self.reply(status, b"controlled fixture", location)

    def fetch(port, path):
        client = HTTPSConnection(PUBLIC_HOST, port, timeout=5, context=client_tls)
        client._create_connection = lambda address, *args: socket.create_connection(("127.0.0.1", address[1]), *args)
        try:
            client.request("GET", path)
            response = client.getresponse()
            response.read()
            return response.status, response.getheader("Location")
        finally:
            client.close()

    results = []
    with serve(SafeRoutes, server_tls) as port:
        for case, destination in CASES.items():
            status, location = fetch(port, "/test/" + case)
            final = urljoin(ORIGIN, location) if location is not None else None
            if location is not None:
                require(final in {DEFAULT, ALLOWED}, final)
                final_status, following = fetch(port, urlsplit(final).path)
                require(final_status == 200 and following is None, (final_status, following))
            results.append({"case": case, "requestedTarget": destination, "traceRef": ref + "/" + case, "chainComplete": True,
                            "initialStatus": status, "locations": [location] if location else [], "finalTarget": final})
    return {"clientRunRef": ref, "cases": results}


def verify_redirect_policy(app, binding, preview, record_batch, examples=None):
    configured = [dict(binding(rule, module=MODULE), parameters={"evidenceSubject": SUBJECT, "evidenceTarget": TARGET,
                       "evidenceEnvironment": ENVIRONMENT}) for rule in (OWNER, RULE)]
    previous = app.snapshot()
    trial = preview(app, previous, configured)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(previous, configured)
    tls = proxy_context(app.directory)
    baseline = observe(tls, app.base)
    require([row["initialStatus"] for row in baseline["cases"]] == [302, 403, 302, 400], baseline)

    def report(revision, candidate):
        return {"routingScope": TARGET, "routeContractRef": "contract://redirect/approved-guides", "routingReviewRef": "review://redirect/" + revision,
                "targetPolicy": {"policyRef": "policy://guides/allow-https-guide", "allowedTargets": [{"pathPrefixUrl": ORIGIN + "/guide"}],
                                 "clientOrigin": ORIGIN, "safeFallback": "/home", "safeFallbackRef": "policy://guides/safe-home",
                                 "baseline": baseline, "current": candidate}}

    def submit(revision, material, source, expected=201, token=None, **overrides):
        request = {"ruleId": OWNER, "ruleVersion": "1.7.0", "headSha": revision, "comparisonBaseSha": app.base, "moduleKey": MODULE,
                   "subjectPath": SUBJECT, "environment": ENVIRONMENT, "sourceRef": source,
                   "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material, **overrides}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=request, **options)

    def scan():
        return app.runtime(app.scan())

    def statuses(run):
        return {row["ruleId"]: row["status"] for row in run["evidenceReviews"]}

    # 违规输入只作为已采集的合成观察记录提供。测试服务器只执行受限路由。
    source = "fixture://synthetic-client-observation/" + app.head
    recorded = observe(tls, app.head)
    recorded["clientRunRef"] = source
    recorded["cases"][1] = dict(recorded["cases"][1], initialStatus=302, locations=[OUTSIDE, DEFAULT],
                                finalTarget=DEFAULT, traceRef=source + "/path-boundary")
    observed = report(app.head, recorded)
    submit(app.head, observed, source, expected=400, ruleVersion="1.6.0")
    submit(app.head, observed, source, expected=403, token=DEV)
    unbound = submit(app.head, observed, source, comparisonBaseSha="0" * 40)
    missing = scan()
    require(statuses(missing) == dict.fromkeys((OWNER, RULE), "NOT_COVERED") and not missing["newHits"], missing)
    accepted = submit(app.head, observed, source)
    first = scan()
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 1
            and statuses(first) == dict.fromkeys((OWNER, RULE), "HIT"), first)
    hit = first["newHits"][0]
    require(len(first["rawHits"]) == 1 and hit["ruleId"] == OWNER and "跳转" in hit["description"], hit)
    finding = hit["findingId"]
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and repeat["newHits"][0]["findingId"] == finding, repeat)

    write_plan(app.repo, "validated restricted responses")
    fixed = commit(app.repo, "replace synthetic discrepancy with verified redirects and denials", 42)
    actual = observe(tls, fixed)
    partial = dict(actual, cases=[dict(case, chainComplete=False) if case["case"] == "path-boundary" else case for case in actual["cases"][:2]])
    incomplete = submit(fixed, report(fixed, partial), actual["clientRunRef"])
    waiting = scan()
    require(statuses(waiting) == dict.fromkeys((OWNER, RULE), "NOT_COVERED")
            and app.call("/findings/" + finding)["status"] != "RESOLVED", waiting)
    passed = submit(fixed, report(fixed, actual), actual["clientRunRef"])
    repaired = scan()
    closed = app.call("/findings/" + finding)
    require(repaired["snapshotId"] == release["snapshotId"] and not repaired["rawHits"]
            and statuses(repaired) == dict.fromkeys((OWNER, RULE), "PASS") and closed["status"] == "RESOLVED"
            and closed["resolvedRunId"] == repaired["runId"], (repaired, closed))
    record_batch(examples, "rule-executors-60-redirect-policy.json", trial, first, repeat, repaired, [closed],
                 reports=[unbound, accepted, incomplete, passed], missingChainRun=waiting["runId"])
    print(json.dumps({"redirectPolicyRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": 1}))
