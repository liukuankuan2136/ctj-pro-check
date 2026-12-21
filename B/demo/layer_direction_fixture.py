"""使用固定 Git 快照中的 Java 调用栈验收架构分层评审。"""

from datetime import datetime, timezone
import json

from init import commit, git, write
from java_evidence_probe import JavaEvidenceProbe
from verify import DEV, REPO, require

RULE = "SS-06-01-01"
JAVA = "app-web/src/main/java/"
SUBJECT = "app-web/architecture/layers.md"
API = JAVA + "example/web/Api.java"
SERVICE = JAVA + "example/service/Ledger.java"
STORE = JAVA + "example/dao/Store.java"
TRACE = JAVA + "example/trace/Trace.java"
HARNESS = JAVA + "example/trace/LayerProbe.java"
WEB = """package example.web;
import example.service.Ledger;
import example.trace.Trace;
public class Api {
    public static int serve() {
        Trace.enter();
        return Ledger.openEntry();
    }
    public static int legacy() {
        Trace.enter();
        return Ledger.oldEntry();
    }
}
"""
LEDGER = """package example.service;
import example.dao.Store;
import example.trace.Trace;
public class Ledger {
    public static int openEntry() {
        Trace.enter();
        return Store.load();
    }
    public static int oldEntry() {
        Trace.enter();
        return Store.load();
    }
    public static int cached() {
        Trace.enter();
        return 1;
    }
}
"""
GOOD = """package example.dao;
import example.trace.Trace;
public class Store {
    public static int load() {
        Trace.enter();
        return 1;
    }
}
"""
BAD = GOOD.replace("        return 1;", "        return example.service.Ledger.cached();")
TRACER = """package example.trace;
import java.util.stream.Collectors;
public class Trace {
    public static void enter() {
        var frames = StackWalker.getInstance().walk(s -> s.skip(1).limit(2).collect(Collectors.toList()));
        var callee = frames.get(0);
        var caller = frames.get(1);
        System.out.println(caller.getClassName() + "#" + caller.getMethodName() + "()|"
            + callee.getClassName() + "#" + callee.getMethodName() + "()|" + caller.getLineNumber());
    }
}
"""
PROBE = """package example.trace;
import example.web.Api;
public class LayerProbe {
    public static void main(String[] args) {
        if (args[0].equals("legacy")) {
            Api.legacy();
        } else {
            Api.serve();
        }
    }
}
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, SUBJECT, "# Ledger architecture\n\nWeb uses the open entry. Service calls DAO.\n")
    for path, content in ((API, WEB), (SERVICE, LEDGER), (STORE, GOOD), (TRACE, TRACER), (HARNESS, PROBE)):
        write(repo, path, content)
    base = commit(repo, "base reviewed layer layout", 25)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, STORE, BAD)
    return base, commit(repo, "make DAO call back into service", 26)


def verify_layers(app, binding, preview, record_batch, examples=None):
    initial = app.snapshot()
    env, target = "controlled-layer-review", "ledger-boundary"
    bindings = [dict(binding(RULE), parameters={"evidenceSubject": SUBJECT, "evidenceEnvironment": env,
                                               "evidenceTarget": target})]
    planned = preview(app, initial, bindings)
    require(not planned["conflicts"] and planned["triggerableRuleCount"] == 1, planned)
    release = app.publish(initial, bindings)
    probe = JavaEvidenceProbe()

    def observe(revision, mode="open"):
        events = probe.observe(app.repo, revision, (API, SERVICE, STORE, TRACE, HARNESS), "example.trace.LayerProbe", mode)
        artifact = f"ci://layer-stack/{revision}/{mode}"
        calls = []
        for event in events[1:]:
            caller, target_symbol, line = event.split("|")
            source = JAVA + caller.partition("#")[0].replace(".", "/") + ".java"
            line = int(line)
            require(line > 0 and target_symbol.partition("#")[2] in git(app.repo, "show", f"{revision}:{source}").splitlines()[line - 1],
                    (source, line, target_symbol))
            calls.append({"fromSymbol": caller, "toSymbol": target_symbol, "sourcePath": source, "callSite": f"L{line}"})
        return {"architectureScope": target, "architectureRef": f"git:{revision}:{SUBJECT}",
                "reviewRef": artifact, "architectureComplete": True, "tracesComplete": True,
                "layers": [{"layerId": layer, "namespaces": ["example." + layer.lower()]}
                           for layer in ("WEB", "SERVICE", "DAO")],
                "allowedDirections": [{"fromLayer": "WEB", "toLayer": "SERVICE", "entrySymbols": ["example.service.Ledger#openEntry()"]},
                                      {"fromLayer": "SERVICE", "toLayer": "DAO"}],
                "approvedExceptions": [], "traces": [{"traceRef": artifact, "calls": calls}]}

    def submit(revision, material, expected=201, token=None, **overrides):
        data = {"ruleId": RULE, "ruleVersion": "1.7.0", "headSha": revision, "moduleKey": "app-web",
                "subjectPath": SUBJECT, "environment": env, "sourceRef": material["reviewRef"],
                "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material, **overrides}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", data=data, expected=expected, **options)

    base = observe(app.base)
    head = observe(app.head)
    submit(app.head, head, expected=400, ruleVersion="1.6.0")
    submit(app.head, head, expected=403, token=DEV)
    no_review = app.runtime(app.scan())
    require(no_review["evidenceReviews"][0]["status"] == "NOT_COVERED", no_review["evidenceReviews"])
    incomplete = submit(app.head, dict(head, traces=[]))
    require(incomplete["status"] == "NOT_COVERED", incomplete)
    legacy = submit(app.base, observe(app.base, "legacy"), environment="unpublished-entry-review")
    require(legacy["status"] == "HIT" and "oldEntry()" in legacy["reason"], legacy)
    approved = submit(app.head, dict(head, approvedExceptions=[dict(head["traces"][0]["calls"][-1],
                      approvalRef="review://ledger-migration", reason="temporary backwards compatibility")]),
                      environment="approved-exception-review")
    require(approved["status"] == "PASS", approved)
    baseline = submit(app.base, base)
    rejected = submit(app.head, head)
    require(rejected["status"] == "HIT" and "DAO → SERVICE" in rejected["reason"], rejected)
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 1, first)
    finding = first["newHits"][0]["findingId"]
    repeated = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeated["createdFindingCount"] == 0 and repeated["newHits"][0]["findingId"] == finding, repeated)
    write(app.repo, STORE, GOOD + "\n// 复验数据层调用边界。\n")
    fixed = commit(app.repo, "remove reverse direction", 27)
    missing = app.runtime(app.scan())
    require(missing["evidenceReviews"][0]["status"] == "NOT_COVERED"
            and app.call("/findings/" + finding)["status"] != "RESOLVED", missing["coverage"])
    fresh = submit(fixed, observe(fixed))
    repaired = app.runtime(app.scan())
    require(repaired["evidenceReviews"][0]["status"] == "PASS" and not repaired["newHits"], repaired)
    closed = app.call("/findings/" + finding)
    require(closed["status"] == "RESOLVED" and closed["resolvedRunId"] == repaired["runId"], closed)
    record_batch(examples, "rule-executors-52-layer-direction.json", planned, first, repeated, repaired, [closed],
                 evidenceReports=[incomplete, legacy, approved, baseline, rejected, fresh],
                 missingRecheck={key: missing[key] for key in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"layerRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeated["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": 1}))
