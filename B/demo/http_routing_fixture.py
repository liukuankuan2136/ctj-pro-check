"""验收真实本地 HTTPS 反向代理及同一请求内的应用分派。"""

from contextlib import contextmanager
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
from threading import Thread

from init import commit, git, write
from verify import DEV, REPO, require

OWNER = "SS-01-10-10"
DEPLOYMENT = "SS-06-03-05"
MODULE = "app-web"
SUBJECT = MODULE + "/src/main/resources/routes.json"
TARGET = "deployment:account-routes"
ENVIRONMENT = "controlled-https-proxy"
PUBLIC_HOST = "portal.fixture.test"
EXTERNAL_ORIGIN = "https://client.fixture.test"
BROKER = "fixture.AccountBroker"


def config(repo, internal, external):
    write(repo, SUBJECT, json.dumps({"internal": internal, "external": external}, indent=2) + "\n")


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    config(repo, "FORWARD", "BROKER")
    base = commit(repo, "route internally and use broker for external target", 36)
    git(repo, "switch", "-qc", "demo/review")
    config(repo, "REDIRECT", "LITERAL")
    return base, commit(repo, "replace forward and broker with direct redirects", 37)


def proxy_context(directory):
    openssl = shutil.which("openssl")
    if openssl is None:
        git_root = Path(shutil.which("git")).parent.parent
        openssl = next((str(candidate) for candidate in (git_root / "usr/bin/openssl.exe", git_root / "mingw64/bin/openssl.exe")
                        if candidate.is_file()), None)
    require(openssl, "HTTPS routing fixture requires the OpenSSL command")
    key = directory / "fixture-tls.key"
    certificate = directory / "fixture-tls.pem"
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-batch",
                    "-subj", f"/CN={PUBLIC_HOST}", "-addext", f"subjectAltName=DNS:{PUBLIC_HOST}",
                    "-keyout", str(key), "-out", str(certificate)], check=True, capture_output=True)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(certificate, key)
    client = ssl.create_default_context(cafile=str(certificate))
    return server, client


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def reply(self, code, payload, location=None):
        self.send_response(code)
        if location is not None:
            self.send_header("Location", location)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@contextmanager
def serve(handler, tls=None):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        if tls is not None:
            server.socket = tls.wrap_socket(server.socket, server_side=True)
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join()


def observe(app, revision, tls):
    policies = json.loads(git(app.repo, "show", f"{revision}:{SUBJECT}"))
    traces = {}
    proxy_hosts = []
    application_origins = []
    ref = "ci://routing/" + revision
    proxy_tls, client_tls = tls

    class Origin(Handler):
        def do_GET(self):
            observation = {"forwardObserved": False, "observedBroker": None, "brokerLocation": None}
            traces[self.headers["X-Trace-Id"]] = observation
            if self.headers.get("X-Forwarded-Host"):
                application_origins.append(self.headers["X-Forwarded-Proto"] + "://" + self.headers["X-Forwarded-Host"])
            if self.path == "/inside":
                if policies["internal"] == "FORWARD":
                    self.dashboard(observation)
                else:
                    self.reply(302, b"", "/dashboard")
            elif self.path == "/outside":
                if policies["external"] == "BROKER":
                    self.reply(303, b"", self.account_broker(observation))
                elif policies["external"] == "LITERAL_HTTPS":
                    self.reply(303, b"", EXTERNAL_ORIGIN + "/sign-in")
                else:
                    self.reply(303, b"", "http://client.fixture.test/sign-in")
            else:
                self.reply(404, b"missing")

        def dashboard(self, observation):
            observation.update(forwardObserved=True, forwardTargetPath="/dashboard")
            self.reply(200, b"dashboard")

        def account_broker(self, observation):
            location = EXTERNAL_ORIGIN + "/sign-in"
            observation.update(observedBroker=BROKER, brokerLocation=location)
            return location

    def read_cases(port, through_proxy):
        cases = []
        for kind, route in (("INTERNAL", "/inside"), ("EXTERNAL", "/outside")):
            trace = ("proxy" if through_proxy else "direct") + "-" + kind
            if through_proxy:
                client = HTTPSConnection(PUBLIC_HOST, port, timeout=5, context=client_tls)
                # 让真实 TLS 校验证书域名，同时把网络传输限定在本地测试服务器。
                client._create_connection = lambda address, *args: socket.create_connection(("127.0.0.1", address[1]), *args)
            else:
                client = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                client.request("GET", route, headers={"X-Trace-Id": trace, "Host": PUBLIC_HOST})
                response = client.getresponse()
                payload = response.read()
                context = traces[trace]
                if context["forwardObserved"]:
                    require(payload == b"dashboard", payload)
                cases.append(dict(context, kind=kind, responseObserved=True, dispatchTraceComplete=True,
                                  traceRef=ref + "/" + trace, httpStatus=response.status, location=response.getheader("Location"),
                                  registeredTargetPath="/dashboard", brokerTraceRef=ref + "/broker/" + trace))
            finally:
                client.close()
        return cases

    with serve(Origin) as upstream_port:
        class Proxy(Handler):
            def do_GET(self):
                require(isinstance(self.connection, ssl.SSLSocket), "TLS is required on fixture proxy")
                proxy_hosts.append(self.headers["Host"])
                connection = HTTPConnection("127.0.0.1", upstream_port, timeout=5)
                try:
                    connection.request("GET", self.path, headers={"X-Trace-Id": self.headers["X-Trace-Id"],
                                       "X-Forwarded-Proto": "https", "X-Forwarded-Host": PUBLIC_HOST})
                    upstream = connection.getresponse()
                    self.reply(upstream.status, upstream.read(), upstream.getheader("Location"))
                finally:
                    connection.close()

        direct = read_cases(upstream_port, False)
        with serve(Proxy, proxy_tls) as proxy_port:
            proxied = read_cases(proxy_port, True)
    require(proxy_hosts == [PUBLIC_HOST, PUBLIC_HOST], proxy_hosts)
    require(application_origins == ["https://" + PUBLIC_HOST, "https://" + PUBLIC_HOST], application_origins)
    return {"jobRef": ref, "direct": direct, "deployment": {"deploymentRef": ref + "/environment",
             "expectedPublicOrigin": "https://" + PUBLIC_HOST, "observedPublicOrigin": "https://" + proxy_hosts[0],
             "observedApplicationOrigin": application_origins[0],
             "receivedViaProxy": True, "proxyTraceRef": ref + "/tls-proxy", "cases": proxied}}


def verify_http_routing(app, binding, preview, record_batch, examples=None):
    params = {"evidenceSubject": SUBJECT, "evidenceTarget": TARGET, "evidenceEnvironment": ENVIRONMENT}
    configured = [dict(binding(rule, module=MODULE), parameters=params) for rule in (OWNER, DEPLOYMENT)]
    previous = app.snapshot()
    trial = preview(app, previous, configured)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(previous, configured)
    tls = proxy_context(app.directory)
    baseline = observe(app, app.base, tls)

    def material(revision):
        return {"routingScope": TARGET, "routeContractRef": "contract://accounts/routes", "routingReviewRef": "review://accounts/" + revision,
                "requiredKinds": ["INTERNAL", "EXTERNAL"], "registeredBroker": BROKER, "registeredExternalOrigins": [EXTERNAL_ORIGIN],
                "baseline": baseline, "current": observe(app, revision, tls)}

    def submit(revision, report, expected=201, token=None, **overrides):
        data = {"ruleId": OWNER, "ruleVersion": "1.7.0", "headSha": revision, "comparisonBaseSha": app.base, "moduleKey": MODULE,
                "subjectPath": SUBJECT, "environment": ENVIRONMENT, "sourceRef": report["current"]["jobRef"],
                "collectedAt": datetime.now(timezone.utc).isoformat(), "material": report, **overrides}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **options)

    def scan():
        return app.runtime(app.scan())

    def statuses(run):
        return {item["ruleId"]: item["status"] for item in run["evidenceReviews"]}

    failed = material(app.head)
    require(failed["current"]["deployment"]["cases"][0]["httpStatus"] == 302, failed)
    submit(app.head, failed, expected=400, ruleVersion="1.6.0")
    submit(app.head, failed, expected=403, token=DEV)
    outside = submit(app.head, failed, comparisonBaseSha="0" * 40)
    pending = scan()
    require(statuses(pending) == dict.fromkeys((OWNER, DEPLOYMENT), "NOT_COVERED") and not pending["newHits"], pending)
    report = submit(app.head, failed)
    first = scan()
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 1
            and statuses(first) == dict.fromkeys((OWNER, DEPLOYMENT), "HIT"), first)
    hit = first["newHits"][0]
    require(len(first["rawHits"]) == 1 and hit["ruleId"] == OWNER, first["rawHits"])
    finding = hit["findingId"]
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and repeat["newHits"][0]["findingId"] == finding, repeat)

    config(app.repo, "FORWARD", "LITERAL_HTTPS")
    partial_fix = commit(app.repo, "retain literal HTTPS redirect without the broker", 38)
    bypass = submit(partial_fix, material(partial_fix))
    remaining = scan()
    require("组件" in bypass["reason"] and statuses(remaining) == dict.fromkeys((OWNER, DEPLOYMENT), "HIT")
            and remaining["createdFindingCount"] == 0 and remaining["newHits"][0]["findingId"] == finding, remaining)

    config(app.repo, "FORWARD", "BROKER")
    fixed = commit(app.repo, "restore forward and HTTPS URL broker", 39)
    actual = material(fixed)
    absent = submit(fixed, dict(actual, current={key: value for key, value in actual["current"].items() if key != "deployment"}))
    wrong = submit(fixed, dict(actual, current=dict(actual["current"], deployment=dict(actual["current"]["deployment"],
                    observedPublicOrigin="https://other.fixture.test"))))
    app_only = dict(actual, routingScope="application:account-routes", requiredKinds=["INTERNAL"],
                    baseline={"jobRef": baseline["jobRef"], "direct": baseline["direct"][:1]},
                    current={"jobRef": actual["current"]["jobRef"], "direct": actual["current"]["direct"][:1]})
    app_only.pop("registeredBroker")
    app_only.pop("registeredExternalOrigins")
    direct = submit(fixed, app_only)
    require(direct["status"] == "PASS" and direct["assessmentFacts"]["deploymentStatus"] == "NOT_COVERED", direct)
    uncovered = scan()
    require(statuses(uncovered) == dict.fromkeys((OWNER, DEPLOYMENT), "NOT_COVERED")
            and app.call("/findings/" + finding)["status"] != "RESOLVED", uncovered)
    require(all(direct["evidenceId"] not in row["headEvidenceIds"] for row in uncovered["evidenceReviews"]), uncovered)
    corrected = submit(fixed, actual)
    repaired = scan()
    closed = app.call("/findings/" + finding)
    require(repaired["snapshotId"] == release["snapshotId"] and not repaired["rawHits"]
            and statuses(repaired) == dict.fromkeys((OWNER, DEPLOYMENT), "PASS") and closed["status"] == "RESOLVED"
            and closed["resolvedRunId"] == repaired["runId"], (repaired, closed))
    record_batch(examples, "rule-executors-59-http-routing.json", trial, first, repeat, repaired, [closed],
                 reports=[outside, report, bypass, absent, wrong, corrected], missingProxyRun=uncovered["runId"],
                 literalHttpsRun=remaining["runId"])
    print(json.dumps({"httpRoutingRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": 1}))
