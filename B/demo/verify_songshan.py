"""Verify the Songshan catalog and first four detectors against a real Git fixture."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
from threading import Barrier
import time
from urllib.parse import quote, urlencode
from urllib.request import urlopen

from init import commit, git, write
import code_checklist_fixture
import design_checklist_fixture
import error_checklist_fixture
import identifier_fixture
import layout_fixture
import logging_evidence_fixture
import java_logging_fixture
import test_scope_fixture
import mysql_constraint_fixture
import mysql_index_evidence_fixture
import mysql_query_evidence_fixture
import java_log_message_fixture
import production_log_fixture
import java_source_declarations_fixture
import java_api_contract_fixture
import java_deprecated_fixture
import mysql_projection_fixture
import java_switch_fixture
import editor_format_fixture
import java_iteration_fixture
import java_indent_fixture
import java_layout_fixture
import calendar_evidence_fixture
import collection_evidence_fixture
import java_camel_fixture
import object_contract_fixture
import collection_behavior_fixture
import error_code_fixture
import error_delivery_fixture
import transaction_result_fixture
import test_automation_fixture
import air_evidence_fixture
import catch_review_fixture
import layer_direction_fixture
import orm_update_fixture
import maven_reactor_fixture
import library_release_fixture
import api_enum_fixture
import library_dependency_fixture
import platform_dependency_fixture
import http_routing_fixture
import redirect_policy_fixture
import request_boundary_fixture
import method_order_fixture
import mysql_checklist_fixture
import mysql_ddl_fixture
import mysql_plan_evidence_fixture
import punctuation_fixture
import review_checklist_fixture
from songshan_catalog import AUTOMATION, PDF_DIGEST, verify_catalog
from songshan_fixture import (AMOUNT, BRACES, EXTERNAL, EXTERNAL_POOL, FINALLY, JAVA, LOCAL_AMOUNT,
                              LOCAL_POOL, POOL, initialize, repair)
from verify import Cloud, DEV, PRODUCT, REPO, ROOT, require

BRACE_RULE = "SS-01-08-03"
DECIMAL_RULE = "SS-01-04-12"
POOL_RULE = "SS-01-07-04"
FINALLY_RULE = "SS-02-02-07"
RULE_IDS = {BRACE_RULE, DECIMAL_RULE, POOL_RULE, FINALLY_RULE}
ENUM_RULE = "SS-01-01-18"
LONG_RULE = "SS-01-02-02"
SOURCE_ONLY = "SS-01-03-12"
ENVIRONMENT = "SS-04-01-09"
MYSQL_RULE = "SS-05-02-01"
PARENT = "SS-01-01-17"
DEV_SECOND = "local-verification-second-developer"
APP_WEB = "app-web"
CATALOG = REPO + "/rule-catalog"


def binding(rule, module=APP_WEB, role="DEVELOPER", exception=None):
    result = {"ruleId": rule, "ruleVersion": "1.7.0", "moduleKey": module, "enabled": True,
              "recipientRole": role, "parameters": {}}
    if exception:
        result["exception"] = exception
    return result


def catalog(app, **query):
    return app.call(CATALOG + "?" + urlencode({"targetBranch": "main", **query}))


def single(app, rule_id):
    items = catalog(app, q=rule_id)["items"]
    return next(row for row in items if row["ruleId"] == rule_id)


def module(row, module_key):
    return next(decision for decision in row["moduleReadiness"] if decision["moduleKey"] == module_key)


def preview(app, snapshot, bindings):
    return app.call(REPO + "/rule-releases/preview", method="POST", data={
        "targetBranch": "main", "basedOnSnapshotId": snapshot["snapshotId"], "bindings": bindings,
    })


def verify_runtime_catalog(app):
    app.call(CATALOG + "?targetBranch=main", None, expected=401)
    first = catalog(app, handbookOnly="true", limit=100)
    require(first["total"] == first["handbookCount"] == 315 and len(first["sections"]) == 24, "目录总数")
    current = first
    records = list(first["items"])
    while current["nextCursor"]:
        current = catalog(app, handbookOnly="true", limit=100, cursor=current["nextCursor"])
        records.extend(current["items"])
    verify_catalog(records)
    require(catalog(app, q="控制体花括号", chapter=1, section="1.08", level="MANDATORY",
                    capability="AUTOMATED")["total"] == 1, "编号、标题、章节、等级及能力筛选")
    require(catalog(app, level="REFERENCE")["total"] == 36 and catalog(app, capability="AUTOMATED",
            handbookOnly="true")["total"] == len(AUTOMATION), "可自动执行目录")
    require(catalog(app, q="不存在的规则")["total"] == 0, "空查询")
    require(single(app, PARENT)["childRuleIds"] == [PARENT + ".1", PARENT + ".2"]
            and single(app, PARENT + ".2")["handbook"]["parentRuleId"] == PARENT, "父子导航")
    require(single(app, SOURCE_ONLY)["evidenceKinds"] == ["SOURCE"]
            and module(single(app, SOURCE_ONLY), APP_WEB)["activationStatus"] == "NOT_ENABLED", "源码待实现")
    require(single(app, "SS-01-01-03")["capability"] == "MANUAL_REVIEW"
            and single(app, "SS-01-01-02")["capability"] == "AUTOMATED"
            and single(app, "SS-03-01-01")["capability"] == "TEST_REQUIRED"
            and single(app, ENVIRONMENT)["capability"] == "ENVIRONMENT_REQUIRED", "评审、测试和环境证据")
    require(module(single(app, MYSQL_RULE), "ledger-jdbc")["activationStatus"] == "NOT_APPLICABLE", "H2 上的 MySQL 规则")
    require(single(app, "SS-02-02-04")["relatedRules"][0]["ruleId"] == "CR-08.java-empty-catch"
            and single(app, "CR-08.java-empty-catch")["relatedRules"][0]["relation"] == "PARTIAL", "双向部分映射")
    pdf_path = "/handbooks/songshan-1.7.0/" + quote("Java开发手册（嵩山版）.pdf")
    with urlopen(f"http://127.0.0.1:{app.port}" + pdf_path, timeout=10) as source:
        require(hashlib.sha256(source.read()).hexdigest() == PDF_DIGEST, "运行页面的原书与索引一致")
    print("PASS live catalog: 315 records, 24 groups, filters, hierarchy, H2 and evidence states")


def first_batch(app, example=None):
    old = app.snapshot()
    bindings = [binding(BRACE_RULE), binding(DECIMAL_RULE), binding(POOL_RULE), binding(FINALLY_RULE, role="PRODUCT"),
                binding(SOURCE_ONLY), binding(ENVIRONMENT, "root"), binding(MYSQL_RULE, "ledger-jdbc")]
    trial = preview(app, old, bindings + [binding(PARENT)])
    require(any(item["ruleId"] == PARENT for item in trial["conflicts"]), "导航父条不能发布")
    draft = preview(app, old, bindings)
    require(not draft["conflicts"] and draft["triggerableRuleCount"] == 4, "预览区分可触发与缺少能力")
    by_rule = {r["ruleId"]: r for r in draft["rules"]}
    for rule, module_key, expected in [(SOURCE_ONLY, APP_WEB, "MISSING_DETECTOR"),
                                        (ENVIRONMENT, "root", "EVIDENCE_REQUIRED"),
                                        (MYSQL_RULE, "ledger-jdbc", "NOT_APPLICABLE")]:
        require(module(by_rule[rule], module_key)["activationStatus"] == expected, (rule, expected))
    release = app.publish(old, bindings)
    require(module(single(app, BRACE_RULE), APP_WEB)["canTrigger"], "目录显示已发布可触发")
    run = app.runtime(app.scan())
    require(run["status"] == "PARTIAL" and run["executedRuleCount"] == 4
            and run["createdFindingCount"] == 4 and run["snapshotId"] == release["snapshotId"], run)
    require([(h["ruleId"], h["subjectPath"]) for h in run["newHits"]] ==
            [(BRACE_RULE, BRACES), (DECIMAL_RULE, AMOUNT), (POOL_RULE, POOL), (FINALLY_RULE, FINALLY)], run["newHits"])
    require(len(run["rawHits"]) == 8 and {h["ruleId"] for h in run["rawHits"]} == RULE_IDS, run["rawHits"])
    require(all(hit["findingDisposition"] == "CREATED" and hit["findingId"] for hit in run["newHits"]), "命中对应真实待办")
    require(sum(hit["findingDisposition"] == "NOT_DISPATCHED" for hit in run["rawHits"]) == 4, "四个存量不派发")
    for path, rule, status in [(EXTERNAL, DECIMAL_RULE, "NOT_COVERED"), (EXTERNAL_POOL, POOL_RULE, "NOT_COVERED"),
                               (LOCAL_AMOUNT, DECIMAL_RULE, "PASS"), (LOCAL_POOL, POOL_RULE, "PASS")]:
        selected = [row for row in run["coverage"] if row["ruleId"] == rule and row["path"] == path]
        require(len(selected) == 1 and selected[0]["status"] == status and selected[0]["detectorExecuted"], (path, selected))
    for rule, status, activation in [(SOURCE_ONLY, "NOT_COVERED", "MISSING_DETECTOR"),
                                      (ENVIRONMENT, "NOT_COVERED", "EVIDENCE_REQUIRED"),
                                      (MYSQL_RULE, "NOT_TRIGGERED", "NOT_APPLICABLE")]:
        require(any(c["ruleId"] == rule and c["status"] == status and c["activationStatus"] == activation
                    and not c["detectorExecuted"] for c in run["coverage"]), (rule, run["coverage"]))

    by_author = {"demo-dev": (DEV, {BRACE_RULE, DECIMAL_RULE}, git(app.repo, "rev-parse", "HEAD^")),
                 "demo-dev-second": (DEV_SECOND, {POOL_RULE}, app.head)}
    for user, (token, expect, author_sha) in by_author.items():
        rows = app.mine(token)["items"]
        require({row["ruleId"] for row in rows} == expect and all(
            row["assigneeId"] == user and row["assignmentCommitSha"] == author_sha for row in rows), (user, rows))
    require(app.mine(PRODUCT)["items"] == [], "产品分配前为空")
    queue = app.call(REPO + "/findings?assignmentStatus=PENDING&recipientRole=PRODUCT")["items"]
    product, = queue
    require(product["ruleId"] == FINALLY_RULE and product["assignmentStatus"] == "PENDING", product)
    url = "/findings/" + product["findingId"] + "/actions"
    payload = {"action": "ASSIGN", "targetUserId": "demo-product", "expectedVersion": product["version"],
               "note": "复核 finally 的清理和返回路径"}
    start = Barrier(2)

    def contender(note):
        start.wait(timeout=5)
        return app.call(url, method="POST", data={**payload, "note": note}, expected=(200, 409))

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(contender, (payload["note"], "独立会话核对同一条款")))
    success = [result for result in results if result.get("assigneeId") == "demo-product"]
    require(len(success) == 1 and sum(result.get("code") == "VERSION_CONFLICT" for result in results) == 1, results)
    assigned, = success
    require(assigned["version"] == product["version"] + 1 and
            sum(event["action"] == "ASSIGN" for event in assigned["history"]) == 1, assigned)
    require(app.mine(PRODUCT)["items"][0]["findingId"] == product["findingId"], "只有成功指派进入产品列表")
    print("PASS concurrent assignment: one success, one version conflict, one history event")

    duplicate = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(duplicate["createdFindingCount"] == 0 and all(h["findingDisposition"] == "EXISTING"
            for h in duplicate["newHits"]), "同一固定快照重扫不重复派发")
    fixed_sha = repair(app.repo)
    fixed = app.runtime(app.scan())
    require(fixed["headSha"] == fixed_sha and fixed["snapshotId"] == run["snapshotId"]
            and not fixed["newHits"] and len(fixed["rawHits"]) == 4, fixed["newHits"])
    after = app.call(REPO + "/findings?includeResolved=true")["items"]
    require(len(after) == 4 and all(row["status"] == "RESOLVED" and row["resolvedRunId"] == fixed["runId"]
            for row in after), after)
    require({h["findingId"] for h in run["newHits"]} == {row["findingId"] for row in after}, "保留四个原 findingId")
    history = app.call("/findings/" + product["findingId"])["history"]
    require(any(event["action"] == "ASSIGN" for event in history)
            and any(event["action"] == "RECHECK_RESOLVED" for event in history), history)
    if example:
        common = ("runId", "baseSha", "headSha", "snapshotId", "status", "executedRuleCount", "createdFindingCount")
        resolution = ("findingId", "ruleId", "status", "recipientRole", "assigneeId", "assignmentCommitSha", "resolvedRunId")
        sample = {
            "ruleSnapshot": run["ruleSnapshot"],
            "firstRun": {**{field: run[field] for field in common}, "newHits": run["newHits"], "rawHitCount": len(run["rawHits"]),
                         "coverage": [row for row in run["coverage"] if row["status"] == "NOT_COVERED"]},
            "recheck": {**{field: fixed[field] for field in common}, "newHits": fixed["newHits"], "rawHitCount": len(fixed["rawHits"])},
            "resolvedFindings": [{field: row[field] for field in resolution} for row in after],
            "productFindingHistory": history,
        }
        example.write_text(json.dumps(sample, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"songshanRunId": run["runId"], "baseSha": run["baseSha"], "headSha": run["headSha"],
                      "snapshotId": run["snapshotId"], "findings": run["createdFindingCount"],
                      "fixedHeadSha": fixed_sha, "fixedRunId": fixed["runId"], "resolved": len(after)}))


def control_and_type_edges(app):
    edge = JAVA + "EdgeCases.java"
    write(app.repo, edge, """package example;
import java.math.BigDecimal;
import java.util.concurrent.Executors;
class EdgeCases {
    void run(boolean ready, String[] inputs) {
        if (ready)
            if (inputs.length > 0) action();
        else action();
        for (int i = 0; i < 2; i++) action();
        for (String input : inputs) action();
        while (ready) action();
        do action(); while (ready);
    }

    void action() { }

    BigDecimal widened(float value) {
        return new BigDecimal(value);
    }

    BigDecimal cast(int value) {
        return new BigDecimal((double) value);
    }

    BigDecimal rounded(double value) {
        return new BigDecimal(value, java.math.MathContext.DECIMAL64);
    }

    Object pool() {
        return Executors.newSingleThreadExecutor();
    }

    int outer() {
        try {
            return 4;
        } finally {
            class Local {
                int ownFinally() {
                    try {
                        return 5;
                    } finally {
                        return 6;
                    }
                }
            }
            java.util.function.IntSupplier supplier = () -> {
                try {
                    return 1;
                } finally {
                    return 2;
                }
            };
            System.out.println(new Local().ownFinally() + supplier.getAsInt());
        }
    }
}
""")
    commit(app.repo, "Independent control and overload boundaries", 14)
    run = app.runtime(app.scan())
    hits = [hit for hit in run["newHits"] if hit["subjectPath"] == edge]
    observed = {rule: sum(hit["ruleId"] == rule for hit in hits) for rule in RULE_IDS}
    require(observed == {BRACE_RULE: 7, DECIMAL_RULE: 3, POOL_RULE: 1, FINALLY_RULE: 2}, observed)
    print("PASS control forms, nested ownership, double overloads and qualified Executors")
    typed = [hit["findingId"] for hit in hits if hit["ruleId"] in {DECIMAL_RULE, POOL_RULE}]
    document = (app.repo / edge).read_text(encoding="utf-8")
    write(app.repo, edge, document.replace("import java.math.BigDecimal;", "import absent.BigDecimal;")
          .replace("import java.util.concurrent.Executors;", "import absent.Executors;"))
    commit(app.repo, "Independent missing type evidence during recheck", 15)
    partial = app.runtime(app.scan())
    require(all(any(c["path"] == edge and c["ruleId"] == rule and c["status"] == "NOT_COVERED"
                    for c in partial["coverage"]) for rule in {DECIMAL_RULE, POOL_RULE}), partial["coverage"])
    require(all(app.call("/findings/" + finding)["status"] == "AWAITING_RESCAN" for finding in typed),
            "缺少类型材料时保留原待办")
    print("PASS incomplete recheck retains original typed findings")


def expired_exception(app):
    case = JAVA + "ExceptionWindow.java"
    write(app.repo, case, """package example;
class ExceptionWindow {
    void run(boolean ready) {
        if (ready) System.out.println("review");
    }
}
""")
    commit(app.repo, "Audit exception lifetime", 17)
    expiry = datetime.now(timezone.utc) + timedelta(seconds=5)
    binds = [binding(BRACE_RULE, exception={"reason": "短期例外验收", "expiresAt": expiry.isoformat()})]
    old = app.snapshot()
    require(module(preview(app, old, binds)["rules"][0], APP_WEB)["activationStatus"] == "EXCEPTED", "例外前预览")
    release = app.publish(old, binds)
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["executedRuleCount"] == 0
            and any(row["activationStatus"] == "EXCEPTED" for row in first["coverage"]), first)
    time.sleep(max(0, (expiry - datetime.now(timezone.utc)).total_seconds()) + 0.15)
    require(module(preview(app, app.snapshot(), binds)["rules"][0], APP_WEB)["activationStatus"] == "READY", "例外后预览")
    second = app.runtime(app.scan())
    require(second["runId"] != first["runId"] and second["snapshotId"] == first["snapshotId"]
            and second["headSha"] == first["headSha"] and second["baseSha"] == first["baseSha"], "固定提交和快照重排队")
    require(second["executedRuleCount"] == 1 and any(h["subjectPath"] == case
            and h["findingDisposition"] == "CREATED" for h in second["newHits"]), second["newHits"])
    require(app.scan()["runId"] == second["runId"], "到期后相同生效状态继续去重")
    print("PASS expiry across preview, same-snapshot scan, and deduplication")


def mapping_deduplication(app):
    path = JAVA + "MappedCatch.java"
    write(app.repo, path, """package example;
class MappedCatch {
    void run() {
        try {
            Integer.parseInt("value");
        } catch (NumberFormatException ignored) {
        }
    }
}
""")
    commit(app.repo, "Audit an issue with two catalog sources", 16)
    legacy = {**binding("CR-08.java-empty-catch"), "ruleVersion": "1"}
    target = "example/MappedCatch/run():catch:NumberFormatException:1"
    app.publish(app.snapshot(), [legacy, dict(binding(catch_review_fixture.RULE),
                                               parameters=catch_review_fixture.review_parameters(path, target))])
    revision = git(app.repo, "rev-parse", "HEAD")
    catch_review_fixture.submit(app, revision, "review://empty-catch", [
        {"criterionId": "propagation-or-recovery", "decision": "VIOLATED", "observedFact": "异常未处理",
         "reference": "test://empty-catch"}
    ], subject=path, target=target)
    run = app.runtime(app.scan())
    require(run["createdFindingCount"] == 1 and len(run["newHits"]) == 1, run["newHits"])
    hit = run["newHits"][0]
    require(hit["ruleId"] == "CR-08.java-empty-catch" and hit["subjectPath"] == path
            and hit["relatedRules"][0]["ruleId"] == "SS-02-02-04", hit)
    require(any(row["ruleId"] == "SS-02-02-04" and row["status"] == "NOT_TRIGGERED"
                and row["activationStatus"] == "EVIDENCE_READY" for row in run["coverage"]), run["coverage"])
    print("PASS partial mapping: the project detector owns the empty catch even when a review is submitted")


DECLARATIONS = JAVA + "Declarations.java"
OLD_DECLARATIONS = JAVA + "OldDeclarations.java"
GOOD_DECLARATIONS = JAVA + "GoodDeclarations.java"


def record_batch(directory, name, preview_result, first, rescan, repaired, findings, **details):
    if directory is None:
        return
    run_fields = ("runId", "baseSha", "headSha", "snapshotId", "status", "executedRuleCount", "createdFindingCount",
                  "coverage", "rawHits", "newHits", "evidenceReviews")

    def run_detail(run):
        return {key: run[key] for key in run_fields if key in run}

    result = {"releasePreview": preview_result, "ruleSnapshot": first["ruleSnapshot"], "firstRun": run_detail(first),
              "rescan": run_detail(rescan), "recheck": run_detail(repaired), "findings": findings, **details}
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def initialize_declarations(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    old = "package example;\nenum OldStatus { oldName }\nclass OldAmounts { long previous = 9l; }\n"
    write(repo, OLD_DECLARATIONS, old)
    base = commit(repo, "baseline with existing declarations", 20)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD_DECLARATIONS, "\n" + old)
    write(repo, DECLARATIONS, r"""package example;
@Deprecated
enum /* declaration */
Status {
    @Deprecated
    notStarted,
    DONE { void work() {} };
    static final Status lowerField = DONE;
    void helper() {}
}
class Amounts {
    long decimal = 42l, hex = 0x1l, binary = 0b10_00l, octal = 07l;
    long escaped = 42\u006c;
    String sample = "2l and enum Example";
}
""")
    write(repo, GOOD_DECLARATIONS, """package example;
enum GoodStatusEnum { NOT_STARTED, OK2; int fieldName; }
class GoodAmounts { long widened = 42, explicit = 42L; }
""")
    return base, commit(repo, "introduce declarations and move existing ones", 21)


def declaration_rules(app, examples=None):
    base_release = app.snapshot()
    bindings = [binding(ENUM_RULE), binding(LONG_RULE)]
    trial = preview(app, base_release, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == len(bindings), trial)
    release = app.publish(base_release, bindings)
    first = app.runtime(app.scan())
    require(first["status"] == "COMPLETE" and first["snapshotId"] == release["snapshotId"]
            and first["executedRuleCount"] == 2 and first["createdFindingCount"] == 7, first)
    fresh = first["newHits"]
    require({hit["ruleId"] for hit in fresh} == {ENUM_RULE, LONG_RULE}
            and all(hit["subjectPath"] == DECLARATIONS and hit["findingDisposition"] == "CREATED" for hit in fresh), fresh)
    require(sorted(hit["evidence"][0]["startLine"] for hit in fresh if hit["ruleId"] == ENUM_RULE) == [4, 6], fresh)
    require([hit["ruleId"] for hit in fresh].count(LONG_RULE) == 5, fresh)
    require(sum(hit["subjectPath"] == OLD_DECLARATIONS and hit["findingDisposition"] == "NOT_DISPATCHED"
                for hit in first["rawHits"]) == 3, first["rawHits"])
    require({row["ruleId"] for row in first["coverage"] if row["path"] == GOOD_DECLARATIONS
             and row["status"] == "PASS"} == {ENUM_RULE, LONG_RULE}, first["coverage"])
    rescan = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(rescan["createdFindingCount"] == 0 and len(rescan["newHits"]) == len(fresh)
            and all(hit["findingDisposition"] == "EXISTING" for hit in rescan["newHits"]), rescan)
    findings = {hit["findingId"] for hit in fresh}
    fixed_source = "package example;\nenum StatusEnum { NOT_STARTED, DONE }\nclass Amounts { long value = 42L; }\n"
    write(app.repo, DECLARATIONS, fixed_source)
    commit(app.repo, "correct enum names and long suffixes", 22)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and len(repaired["rawHits"]) == 3, repaired)
    resolved = app.call(REPO + "/findings?includeResolved=true")["items"]
    require({row["findingId"] for row in resolved} == findings and all(
        row["status"] == "RESOLVED" and row["resolvedRunId"] == repaired["runId"] for row in resolved), resolved)
    resolved_details = [app.call("/findings/" + finding) for finding in sorted(findings)]
    for finding in resolved_details:
        history = finding["history"]
        require(any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == repaired["runId"]
                    for row in history), history)
    record_batch(examples, "rule-executors-01-declarations.json", trial, first, rescan, repaired, resolved_details)
    print(json.dumps({"declarationRunId": first["runId"], "baseSha": first["baseSha"], "headSha": first["headSha"],
                      "snapshotId": first["snapshotId"], "rescanRunId": rescan["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": repaired["headSha"],
                      "resolvedFindings": sorted(findings)}))


def evidence_rules(app, examples=None):
    ci, heap, storage = "SS-03-01-03", "SS-06-03-04", "SS-07-01-01"
    environment = "controlled-example"
    subject = OLD_DECLARATIONS
    targets = {ci: "IsolationTest.independent", heap: "example-jvm", storage: "order-storage"}
    bindings = [dict(binding(rule), parameters={"evidenceSubject": subject, "evidenceEnvironment": environment,
                                              "evidenceTarget": targets[rule]})
                for rule in (ci, heap, storage)]
    previous = app.snapshot()
    draft = preview(app, previous, bindings)
    require(not draft["conflicts"] and draft["triggerableRuleCount"] == 3, draft)
    require(all(module(row, APP_WEB)["activationStatus"] == "EVIDENCE_READY" for row in draft["rules"]), draft)
    release = app.publish(previous, bindings)
    endpoint = REPO + "/evidence"
    current = datetime.now(timezone.utc)
    collected = current - timedelta(hours=2)
    materials = {
        ci: {"testCase": "IsolationTest.independent", "jobId": "ci-42", "artifact": "report-42",
             "frameworkVersion": "JUnit fixture", "scenario": "isolation and random order",
             "inputBoundary": "fixture dataset", "assertion": "identical results on the same fixture",
             "isolatedPassed": True, "randomizedPassed": True, "suitePassed": True},
        heap: {"instance": "example-jvm", "jvmVersion": "17", "observationMethod": "LIVE_JVM",
               "sampleScope": "effective process flags", "effectiveInitialBytes": 1024, "effectiveMaxBytes": 1024},
        storage: {"designScope": "order-storage", "designRef": "design-v1", "decisionRef": "review-v1", "reason": "migration and rollback reviewed",
                  "participants": ["reviewer-a", "reviewer-b"], "risks": ["backfill duration"],
                  "openItems": [], "decision": "APPROVED"},
    }

    def submit(rule, head=None, expected=201, token=None, **overrides):
        report = {"ruleId": rule, "ruleVersion": "1.7.0", "moduleKey": APP_WEB, "headSha": head or app.head,
                  "environment": environment, "subjectPath": subject, "sourceRef": "archive://fixture/" + rule,
                  "collectedAt": collected.isoformat(), "validUntil": (current + timedelta(hours=1)).isoformat(),
                  "material": materials[rule], **overrides}
        options = {} if token is None else {"token": token}
        return app.call(endpoint, method="POST", data=report, expected=expected, **options)

    def results(run):
        return {item["ruleId"]: item for item in run["evidenceReviews"]}

    missing = app.runtime(app.scan())
    require(missing["status"] == "PARTIAL" and all(row["status"] == "NOT_COVERED"
            and not row["headEvidenceIds"] for row in results(missing).values()), results(missing))
    for rule in materials:
        submit(rule, expected=400, ruleVersion="1.6.0")
        submit(rule, "0" * 40)
    submit(ci, expected=403, token=DEV)
    submit(ci, material=dict(materials[ci], testCase="DifferentTest.independent"))
    submit(storage, environment="unmatched-environment")
    duplicate_missing = app.runtime(app.scan())
    require(duplicate_missing["runId"] == missing["runId"], duplicate_missing)

    expired = submit(heap, validUntil=(current - timedelta(hours=1)).isoformat())
    after_expiry = app.runtime(app.scan())
    require(results(after_expiry)[heap]["status"] == "NOT_COVERED"
            and results(after_expiry)[heap]["headEvidenceIds"] == [expired["evidenceId"]], results(after_expiry))

    unrelated_baseline = submit(ci, app.base, material=dict(materials[ci], inputBoundary="different dataset"))
    failed = submit(ci, material=dict(materials[ci], isolatedPassed=False))
    incomparable = app.runtime(app.scan())
    require(not incomparable["newHits"] and any(row["aspect"] == "evidenceBaseline"
            and row["status"] == "NOT_COVERED" for row in incomparable["coverage"]), incomparable["coverage"])
    baseline = submit(ci, app.base)
    approved_heap = submit(heap)
    approved_design = submit(storage)
    original = app.runtime(app.scan())
    verified = results(original)
    require(original["snapshotId"] == release["snapshotId"] and original["status"] == "COMPLETE"
            and {k: v["status"] for k, v in verified.items()} == {ci: "HIT", heap: "PASS", storage: "PASS"}, verified)
    require(verified[ci]["baselineEvidenceIds"] == [unrelated_baseline["evidenceId"], baseline["evidenceId"]]
            and verified[ci]["headEvidenceIds"] == [failed["evidenceId"]], verified[ci])
    require(approved_heap["evidenceId"] in verified[heap]["headEvidenceIds"]
            and verified[storage]["headEvidenceIds"] == [approved_design["evidenceId"]], verified)
    hit, = original["newHits"]
    finding = hit["findingId"]
    require(hit["ruleId"] == ci and finding and hit["details"]["evidenceIds"] == [failed["evidenceId"]], hit)
    require(app.call(endpoint + "/" + failed["evidenceId"])["material"]["testCase"] == materials[ci]["testCase"], failed)
    app.call(endpoint + "/" + failed["evidenceId"], token=DEV, expected=403)
    duplicate = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(duplicate["createdFindingCount"] == 0 and duplicate["newHits"][0]["findingId"] == finding, duplicate)

    conflicting = submit(heap, material=dict(materials[heap], effectiveMaxBytes=2048))
    conflict = app.runtime(app.scan())
    require(results(conflict)[heap]["status"] == "NOT_COVERED"
            and "冲突" in results(conflict)[heap]["reason"], results(conflict)[heap])
    require(results(app.runtime({"runId": original["runId"]}))[heap]["status"] == "PASS", original["runId"])

    write(app.repo, subject, "// Added for evidence recheck\n" + (app.repo / subject).read_text(encoding="utf-8"))
    fixed = commit(app.repo, "make isolated test repeatable", 23)
    fixed_reports = [submit(rule, head=fixed) for rule in materials]
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == original["snapshotId"] and repaired["status"] == "COMPLETE"
            and all(row["status"] == "PASS" for row in results(repaired).values()), results(repaired))
    resolved = app.call("/findings/" + finding)
    require(resolved["status"] == "RESOLVED" and resolved["resolvedRunId"] == repaired["runId"], resolved)
    record_batch(examples, "rule-executors-02-evidence.json", draft, original, duplicate, repaired, [resolved],
                 missingEvidenceRun={k: missing[k] for k in ("runId", "headSha", "status", "evidenceReviews")},
                 conflictRun={k: conflict[k] for k in ("runId", "headSha", "status", "evidenceReviews")},
                 reports=[expired, unrelated_baseline, baseline, failed, approved_heap, approved_design, conflicting, *fixed_reports])
    print(json.dumps({"evidenceRunId": original["runId"], "snapshotId": original["snapshotId"],
                      "baseSha": original["baseSha"], "headSha": original["headSha"], "missingRunId": missing["runId"],
                      "failedEvidenceId": failed["evidenceId"], "findingId": finding, "fixedRunId": repaired["runId"],
                      "fixedHeadSha": repaired["headSha"]}))


DATE_MILLIS_RULE = "SS-01-05-03"
DATE_JDBC_RULE = "SS-01-05-04"
DATES = JAVA + "DateAccess.java"
OLD_DATES = JAVA + "EarlierDateUse.java"
GOOD_DATES = JAVA + "SupportedDates.java"
UNKNOWN_DATES = JAVA + "UnavailableDates.java"


def initialize_dates(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    old = """package example;
class EarlierDateUse {
    long millis() { return new java.util.Date().getTime(); }
    java.sql.Time existing;
}
"""
    write(repo, OLD_DATES, old)
    base = commit(repo, "baseline with existing Date API references", 25)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD_DATES, "\n" + old)
    write(repo, DATES, """package example;
import java.util.Date;
import static java.sql.Timestamp.valueOf;
class DateAccess {
    long millis() { return (new Date()).getTime(); }
    Object timestamp() { return valueOf("2020-01-01 00:00:00"); }
    java.sql.Date stored;
    Object sqlDate() { return new java.sql.Date(10L); }
}
""")
    write(repo, GOOD_DATES, """package example;
class SupportedDates {
    static class Timestamp {
        static Object valueOf(String value) { return value; }
    }
    static class Date {
        long getTime() { return 1L; }
    }
    long current() { return System.currentTimeMillis(); }
    long historical() { return new java.util.Date(10L).getTime(); }
    long existing(java.util.Date value) { return value.getTime(); }
    long customDate() { return new Date().getTime(); }
    Object customTimestamp() { return Timestamp.valueOf("value"); }
    java.time.Instant instant;
}
""")
    write(repo, UNKNOWN_DATES, """package example;
import absent.Date;
import absent.Timestamp;
class UnavailableDates {
    long value() { return new Date().getTime(); }
    Timestamp unknown;
}
""")
    return base, commit(repo, "add confirmed and unresolved Date references", 26)


def date_rules(app, examples=None):
    rules = {DATE_MILLIS_RULE, DATE_JDBC_RULE}
    current = app.snapshot()
    bindings = [binding(rule) for rule in sorted(rules)]
    trial = preview(app, current, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(current, bindings)
    first = app.runtime(app.scan())
    require(first["status"] == "PARTIAL" and first["snapshotId"] == release["snapshotId"]
            and first["createdFindingCount"] == 4, first["newHits"])
    require({(hit["ruleId"], hit["evidence"][0]["startLine"]) for hit in first["newHits"]} ==
            {(DATE_MILLIS_RULE, 5), (DATE_JDBC_RULE, 6), (DATE_JDBC_RULE, 7), (DATE_JDBC_RULE, 8)}, first["newHits"])
    require(all(hit["subjectPath"] == DATES and hit["findingDisposition"] == "CREATED"
                for hit in first["newHits"]), first["newHits"])
    require({hit["ruleId"] for hit in first["rawHits"] if hit["subjectPath"] == OLD_DATES
             and hit["findingDisposition"] == "NOT_DISPATCHED"} == rules, first["rawHits"])
    for path, status in ((GOOD_DATES, "PASS"), (UNKNOWN_DATES, "NOT_COVERED")):
        require({row["ruleId"] for row in first["coverage"] if row["path"] == path and row["status"] == status} == rules,
                first["coverage"])
    ids = {hit["findingId"] for hit in first["newHits"]}
    again = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(again["createdFindingCount"] == 0 and {hit["findingId"] for hit in again["newHits"]} == ids, again["newHits"])
    write(app.repo, DATES, """package example;
class DateAccess {
    long millis() { return System.currentTimeMillis(); }
    java.time.Instant stored;
    Object sqlDate() { return java.time.Instant.ofEpochMilli(10L); }
}
""")
    fixed = commit(app.repo, "replace confirmed legacy Date references", 27)
    repaired = app.runtime(app.scan())
    require(repaired["status"] == "PARTIAL" and repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"],
            repaired["coverage"])
    resolved = app.call(REPO + "/findings?includeResolved=true")["items"]
    require({item["findingId"] for item in resolved} == ids and all(
        item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"] for item in resolved), resolved)
    record_batch(examples, "rule-executors-03-dates.json", trial, first, again, repaired,
                 [app.call("/findings/" + finding) for finding in sorted(ids)])
    print(json.dumps({"dateRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": again["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedFindings": sorted(ids)}))


PACKAGE_RULE = "SS-01-01-10"
PACKAGE_SUBJECT = JAVA + "PackageSubject.java"
OLD_PACKAGE = JAVA + "PriorPackage.java"
GOOD_PACKAGE = JAVA + "GoodPackage.java"


def initialize_package_review(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    old = "package example.Legacy;\nclass PriorPackage {}\n"
    write(repo, OLD_PACKAGE, old)
    base = commit(repo, "baseline with existing upper-case package segment", 28)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD_PACKAGE, "\n" + old)
    write(repo, PACKAGE_SUBJECT, "package example.\nReport;\nclass PackageSubject {}\n")
    write(repo, GOOD_PACKAGE, "package example.order;\nclass GoodPackage {}\n")
    return base, commit(repo, "add package naming changes", 29)


def package_review(app, examples=None):
    current = app.snapshot()
    parameters = {"evidenceEnvironment": "team-design-review", "evidenceSubject": PACKAGE_SUBJECT,
                  "evidenceTarget": "report-package"}
    bindings = [dict(binding(PACKAGE_RULE), parameters=parameters)]
    trial = preview(app, current, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 1 and
            module(trial["rules"][0], APP_WEB)["detectorAvailable"], trial)
    release = app.publish(current, bindings)
    first = app.runtime(app.scan())
    hit, = first["newHits"]
    finding = hit["findingId"]
    require(first["status"] == "PARTIAL" and first["snapshotId"] == release["snapshotId"]
            and hit["subjectPath"] == PACKAGE_SUBJECT and hit["evidence"][0]["startLine"] == 2
            and hit["details"]["coverageAspect"] == "source" and finding, hit)
    require({(row["aspect"], row["status"]) for row in first["coverage"] if row["path"] == PACKAGE_SUBJECT}
            == {("source", "HIT"), ("evidence", "NOT_COVERED")}, first["coverage"])
    require(any(row["path"] == GOOD_PACKAGE and row["aspect"] == "source" and row["status"] == "PASS"
                for row in first["coverage"]), first["coverage"])
    require(any(row["subjectPath"] == OLD_PACKAGE and row["findingDisposition"] == "NOT_DISPATCHED"
                for row in first["rawHits"]), first["rawHits"])
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and repeat["newHits"][0]["findingId"] == finding, repeat["newHits"])
    write(app.repo, PACKAGE_SUBJECT, "package example.report;\nclass PackageSubject {}\n")
    fixed = commit(app.repo, "lower-case the new package segment", 30)
    recheck = app.runtime(app.scan())
    resolved = app.call("/findings/" + finding)
    require(recheck["status"] == "PARTIAL" and not recheck["newHits"] and recheck["headSha"] == fixed
            and resolved["status"] == "RESOLVED" and resolved["resolvedRunId"] == recheck["runId"], resolved)
    review = app.call(REPO + "/evidence", method="POST", expected=201, data={
        "ruleId": PACKAGE_RULE, "ruleVersion": "1.7.0", "moduleKey": APP_WEB, "headSha": fixed,
        "subjectPath": PACKAGE_SUBJECT, "environment": parameters["evidenceEnvironment"],
        "sourceRef": "archive://fixture/package-words", "collectedAt": datetime.now(timezone.utc).isoformat(),
        "material": {"packageScope": parameters["evidenceTarget"], "reviewedPackage": "example.report",
                     "policyRef": "approved-names-v1", "decisionRef": "package-review-1",
                     "approvedTerms": [], "decision": "APPROVED", "reason": "词义明确且按单数分段"},
    })
    verified = app.runtime(app.scan())
    require(verified["status"] == "COMPLETE" and verified["createdFindingCount"] == 0
            and {(row["aspect"], row["status"]) for row in verified["coverage"] if row["path"] == PACKAGE_SUBJECT}
            == {("source", "PASS"), ("evidence", "PASS")}, verified["coverage"])
    record_batch(examples, "rule-executors-04-package.json", trial, first, repeat, recheck, [resolved],
                 approvedEvidence=review, verifiedRun={"runId": verified["runId"], "coverage": verified["coverage"],
                                                       "evidenceReviews": verified["evidenceReviews"]})
    print(json.dumps({"packageReviewRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": recheck["runId"],
                      "findingId": finding, "fixedHeadSha": fixed, "verifiedRunId": verified["runId"],
                      "approvedEvidenceId": review["evidenceId"]}))


FAMILY_RULE = "SS-06-02-06"
PLACEMENT_RULE = "SS-06-02-09"
MAVEN_POM = "app-web/pom.xml"
MAVEN_GOOD = "app-web/cases/central/pom.xml"
MAVEN_APPROVED = "app-web/cases/approved/pom.xml"
MAVEN_OLD = "app-web/cases/existing/pom.xml"
MAVEN_PROFILE = "app-web/cases/profile/pom.xml"
MAVEN_UNKNOWN = "app-web/cases/external/pom.xml"
MAVEN_MEMBERS = ("core", "context", "beans")


def maven_dependency(artifact, extra="", group="com.fixture.platform"):
    return (f"<dependency><groupId>{group}</groupId><artifactId>{artifact}</artifactId>"
            f"{extra}</dependency>")


def maven_families(central, misplaced=False, inline=False):
    managed = [
        maven_dependency(name, "<version>" + (("${family.alias}" if i == 1 else "${family.version}") if central else "2.0.0")
                         + "</version>") for i, name in enumerate(MAVEN_MEMBERS)
    ]
    managed.append(maven_dependency("used", "<version>1.0.0</version>", "com.fixture.app"))
    # A normal management-only entry and a BOM import must not create findings.
    managed.append(maven_dependency("optional", "<version>1.0.0</version>", "com.fixture.app"))
    managed.append(maven_dependency("platform-bom", "<version>1.0.0</version><type>pom</type><scope>import</scope>"))
    declarations = [maven_dependency(name) for name in MAVEN_MEMBERS]
    if not misplaced:
        version = "<version>1.0.0</version>" if inline else ""
        declarations.append(maven_dependency("used", version, "com.fixture.app"))
    if inline:
        declarations.append(maven_dependency("temporary", "<version>3.0.0</version>", "com.fixture.app"))
    profile_dependency = maven_dependency("central-plugin-lib", "<version>1</version>", "com.fixture.plugin")
    return f"""<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion><groupId>com.fixture</groupId><artifactId>test-lib</artifactId><version>1.0.0</version>
  <properties><family.version>2.0.0</family.version><family.alias>${{family.version}}</family.alias></properties>
  <dependencyManagement><dependencies>
    {chr(10).join(managed)}
  </dependencies></dependencyManagement>
  <dependencies>
    {chr(10).join(declarations)}
  </dependencies>
  <profiles><profile><id>tools</id><build><plugins><plugin><artifactId>test-plugin</artifactId>
     <dependencies>{profile_dependency}</dependencies>
  </plugin></plugins></build></profile></profiles>
</project>
"""


def maven_profile(repaired):
    template = """<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent><groupId>com.fixture</groupId><artifactId>parent</artifactId><version>1</version><relativePath/></parent>
  <artifactId>profile-consumer</artifactId>
  <profiles><profile><id>integration</id>
    <dependencies>
      {dependency}
      {bad_bom}
    </dependencies>
    {management}
  </profile></profiles>
</project>
"""
    bom = maven_dependency("integration-bom", "<type>pom</type><scope>import</scope><version>1</version>")
    dependency = maven_dependency("instrument", "" if repaired else "<scope>runtime</scope>", "com.fixture.app")
    management = f"<dependencyManagement><dependencies>{bom}</dependencies></dependencyManagement>" if repaired else ""
    return template.format(dependency=dependency, bad_bom="" if repaired else bom, management=management)


def initialize_maven_rules(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    existing = maven_families(False, inline=True)
    write(repo, MAVEN_OLD, existing)
    base = commit(repo, "POM baseline with existing dependency findings", 31)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, MAVEN_OLD, "\n" + existing)
    write(repo, MAVEN_GOOD, maven_families(True))
    write(repo, MAVEN_APPROVED, maven_families(False))
    write(repo, MAVEN_POM, maven_families(False, misplaced=True, inline=True))
    write(repo, MAVEN_PROFILE, maven_profile(False))
    external = maven_families(True).replace("<family.alias>${family.version}</family.alias>", "")
    write(repo, MAVEN_UNKNOWN, external)
    return base, commit(repo, "add locally provable Maven violations and boundaries", 32)


def maven_rules(app, examples=None):
    current = app.snapshot()
    family = dict(binding(FAMILY_RULE), parameters={
        "libraryGroups": {"platform": ["com.fixture.platform:" + name for name in MAVEN_MEMBERS]},
        "approvedManagementPoms": [MAVEN_APPROVED],
    })
    placement = dict(binding(PLACEMENT_RULE), parameters={
        "expectedDirectDependencies": {MAVEN_POM: ["com.fixture.app:used"]},
    })
    bindings = [family, placement]
    invalid_family = dict(family, parameters={"libraryGroups": {"wrong": ["com.fixture.platform:core"]}})
    invalid_placement = dict(placement, parameters={"expectedDirectDependencies": {"../pom.xml": ["wrong"]}})
    invalid = preview(app, current, [invalid_family, invalid_placement])
    require({x["ruleId"] for x in invalid["conflicts"]} == {FAMILY_RULE, PLACEMENT_RULE}, invalid)
    trial = preview(app, current, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(current, bindings)
    run = app.runtime(app.scan())
    require(run["snapshotId"] == release["snapshotId"] and run["status"] == "PARTIAL"
            and run["createdFindingCount"] == 5, run["newHits"])
    fresh = {(h["ruleId"], h["subjectPath"], h["title"]) for h in run["newHits"]}
    require(fresh == {
        (FAMILY_RULE, MAVEN_POM, "库群依赖未使用统一的版本来源"),
        (PLACEMENT_RULE, MAVEN_POM, "直接依赖声明了仲裁版本"),
        (PLACEMENT_RULE, MAVEN_POM, "登记的直接依赖仅存在于版本管理"),
        (PLACEMENT_RULE, MAVEN_PROFILE, "子项目直接依赖指定了 scope"),
        (PLACEMENT_RULE, MAVEN_PROFILE, "BOM 导入位于直接依赖"),
    }, fresh)
    require({h["ruleId"] for h in run["rawHits"] if h["subjectPath"] == MAVEN_OLD
             and h["findingDisposition"] == "NOT_DISPATCHED"} == {FAMILY_RULE, PLACEMENT_RULE}, run["rawHits"])
    states = {(x["ruleId"], x["path"], x["status"]) for x in run["coverage"]}
    require({(rule, path, "PASS") for rule in (FAMILY_RULE, PLACEMENT_RULE)
             for path in (MAVEN_APPROVED, MAVEN_GOOD)} <= states, states)
    require((FAMILY_RULE, MAVEN_UNKNOWN, "NOT_COVERED") in states, states)
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    ids = {hit["findingId"] for hit in run["newHits"]}
    require(repeat["createdFindingCount"] == 0 and {hit["findingId"] for hit in repeat["newHits"]} == ids,
            repeat["newHits"])

    write(app.repo, MAVEN_POM, maven_families(True))
    write(app.repo, MAVEN_PROFILE, maven_profile(True))
    commit(app.repo, "centralize versions and correct Maven declaration locations", 33)
    repaired = app.runtime(app.scan())
    require(repaired["status"] == "PARTIAL" and repaired["snapshotId"] == run["snapshotId"]
            and not repaired["newHits"], repaired["coverage"])
    findings = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(f["status"] == "RESOLVED" and f["resolvedRunId"] == repaired["runId"] for f in findings), findings)
    record_batch(examples, "rule-executors-05-maven.json", trial, run, repeat, repaired, findings)
    print(json.dumps({"mavenRunId": run["runId"], "snapshotId": run["snapshotId"],
                      "baseSha": run["baseSha"], "headSha": run["headSha"], "rescanRunId": repeat["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": repaired["headSha"], "resolvedFindings": sorted(ids)}))


RELEASE_LOCK_RULE = "SS-06-02-03"
ARBITRATION_RULE = "SS-06-02-04"
MAVEN_FEATURE = "com.fixture:feature-lib"
MAVEN_SUPPORT = "com.fixture:support-lib"
MAVEN_SECURITY = "com.fixture:security-lib"


def initialize_maven_evidence(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    pom = maven_families(True)
    write(repo, MAVEN_POM, pom)
    base = commit(repo, "record the original Maven deployment", 34)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, MAVEN_POM, pom.replace("<artifactId>test-lib</artifactId><version>1.0.0</version>",
                                      "<artifactId>test-lib</artifactId><version>1.1.0</version>"))
    return base, commit(repo, "upgrade Maven production artifacts", 35)


def maven_evidence_rules(app, examples=None):
    environment = "production-build"
    target = "app-web-runtime"
    rules = {RELEASE_LOCK_RULE, ARBITRATION_RULE}
    bindings = [dict(binding(rule), parameters={"evidenceEnvironment": environment, "evidenceTarget": target,
                                              "evidenceSubject": MAVEN_POM}) for rule in sorted(rules)]
    before = app.snapshot()
    trial = preview(app, before, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(before, bindings)
    start = datetime.now(timezone.utc) - timedelta(minutes=30)
    expires = datetime.now(timezone.utc) + timedelta(hours=1)

    def submit(rule, material, head=None, expected=201, **changes):
        data = {"ruleId": rule, "ruleVersion": "1.7.0", "moduleKey": APP_WEB, "headSha": head or app.head,
                "subjectPath": MAVEN_POM, "environment": environment, "sourceRef": "archive://fixture/maven/" + rule,
                "collectedAt": start.isoformat(), "validUntil": expires.isoformat(), "material": material}
        if rule == ARBITRATION_RULE:
            data["comparisonBaseSha"] = app.base
        return app.call(REPO + "/evidence", method="POST", expected=expected, data={**data, **changes})

    def decisions(run):
        return {row["ruleId"]: row["status"] for row in run["evidenceReviews"]}

    def locked(coordinate, version, **extra):
        return {"coordinate": coordinate, "requestedVersion": version, "lockedVersion": version,
                "artifactSha256": "a" * 64, "publicationDigests": ["a" * 64], **extra}

    security = locked(MAVEN_SECURITY, "2.0.0-SNAPSHOT", lockedVersion="2.0.0-20261201.120000-2",
                      securityExceptionRef="approval://security-package/fixture")
    baseline_lock = {"buildTarget": target, "productionBuild": True, "lockComplete": True,
                     "productionBuildRef": "build://fixture/production-120", "dependencyLockRef": "build://fixture/lock",
                     "publicationHistoryRef": "registry://fixture/publications",
                     "locks": [locked(MAVEN_FEATURE, "1.0.0"), security]}
    bad_lock = dict(baseline_lock, locks=[
        locked(MAVEN_FEATURE, "1.1.0-SNAPSHOT", lockedVersion="1.1.0-20261201.120000-2"),
        locked(MAVEN_SUPPORT, "3.0.0", publicationDigests=["a" * 64, "b" * 64]),
    ])
    fixed_lock = dict(baseline_lock, locks=[locked(MAVEN_FEATURE, "1.1.0"), security])

    def resolved(coordinate, version, scope="compile", path="app-web > feature > support"):
        return {"coordinate": coordinate, "version": version, "scope": scope, "resolutionPath": path}

    arbitration = {"buildTarget": target, "scenario": "upgrade effective dependency resolution", "inputBoundary": "production runtime graph",
                   "assertion": "changed unrelated artifacts are assessed and pass regression", "jobId": "fixture-maven-21",
                   "mavenVersion": "collector-version", "scopeReviewRef": "review://fixture/feature-list",
                   "baselineTreeRef": "archive://fixture/tree/base", "headTreeRef": "archive://fixture/tree/head",
                   "treesComplete": True, "assessmentsComplete": True, "featureCoordinates": [MAVEN_FEATURE],
                   "baselineDependencies": [resolved(MAVEN_FEATURE, "1.0.0"), resolved(MAVEN_SUPPORT, "3.0.0")],
                   "headDependencies": [resolved(MAVEN_FEATURE + ":jar", "1.1.0"), resolved(MAVEN_SUPPORT, "3.0.0", "runtime")],
                   "assessments": []}

    missing = app.runtime(app.scan())
    require(decisions(missing) == dict.fromkeys(rules, "NOT_COVERED"), missing["coverage"])
    submit(RELEASE_LOCK_RULE, bad_lock, expected=400, ruleVersion="1.6.0")
    submit(ARBITRATION_RULE, arbitration, expected=400, ruleVersion="1.6.0")
    wrong_comparison = submit(ARBITRATION_RULE, arbitration, comparisonBaseSha="0" * 40)
    require(wrong_comparison["status"] == "HIT", wrong_comparison)
    expired = submit(RELEASE_LOCK_RULE, baseline_lock, validUntil=(start + timedelta(minutes=1)).isoformat())
    stale = app.runtime(app.scan())
    require(decisions(stale) == dict.fromkeys(rules, "NOT_COVERED"), stale["coverage"])
    require(any("失效" in row["reason"] for row in stale["evidenceReviews"] if row["ruleId"] == RELEASE_LOCK_RULE)
            and all(not row["headEvidenceIds"] for row in stale["evidenceReviews"] if row["ruleId"] == ARBITRATION_RULE),
            stale["evidenceReviews"])

    incomplete_lock = submit(RELEASE_LOCK_RULE, dict(baseline_lock, locks=[
        locked(MAVEN_FEATURE, "1.1.0", publicationDigests=[]),
    ]))
    incomplete_arbitration = submit(ARBITRATION_RULE, dict(arbitration, treesComplete=False))
    require(incomplete_lock["status"] == incomplete_arbitration["status"] == "NOT_COVERED",
            (incomplete_lock, incomplete_arbitration))
    baseline = submit(RELEASE_LOCK_RULE, baseline_lock, head=app.base)
    require(baseline["status"] == "PASS", baseline)
    lock = submit(RELEASE_LOCK_RULE, bad_lock)
    comparison = submit(ARBITRATION_RULE, arbitration)
    run = app.runtime(app.scan())
    require(run["snapshotId"] == release["snapshotId"] and run["createdFindingCount"] == 2
            and decisions(run) == dict.fromkeys(rules, "HIT"), run["newHits"])
    require("未批准的快照" in lock["reason"] and "锁定摘要" in lock["reason"], lock)
    require(MAVEN_SUPPORT in comparison["reason"] and "3.0.0/runtime" in comparison["reason"]
            and "3.0.0/compile" in comparison["reason"], comparison)
    paired_result = next(row for row in run["evidenceReviews"] if row["ruleId"] == ARBITRATION_RULE)
    require(paired_result["comparisonBaseSha"] == app.base and wrong_comparison["evidenceId"] not in paired_result["headEvidenceIds"],
            paired_result)
    ids = {hit["findingId"] for hit in run["newHits"]}
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and {hit["findingId"] for hit in repeat["newHits"]} == ids,
            repeat["newHits"])

    write(app.repo, MAVEN_POM, "<!-- Validated production dependency changes -->\n" +
          (app.repo / MAVEN_POM).read_text(encoding="utf-8"))
    fixed = commit(app.repo, "verify release identity and unrelated dependency regression", 36)
    good_lock = submit(RELEASE_LOCK_RULE, fixed_lock, head=fixed)
    good_comparison = submit(ARBITRATION_RULE, dict(arbitration, assessments=[
        {"coordinate": MAVEN_SUPPORT, "impactReviewRef": "review://fixture/transitive-scope",
         "regressionReportRef": "archive://fixture/compatibility-tests", "regressionPassed": True},
    ]), head=fixed)
    repaired = app.runtime(app.scan())
    require(decisions(repaired) == dict.fromkeys(rules, "PASS") and not repaired["newHits"], repaired["coverage"])
    findings = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(row["status"] == "RESOLVED" and row["resolvedRunId"] == repaired["runId"] for row in findings), findings)
    record_batch(examples, "rule-executors-06-maven-evidence.json", trial, run, repeat, repaired, findings,
                 missingEvidenceRun=missing["evidenceReviews"], staleEvidenceRun=stale["evidenceReviews"],
                 reports=[wrong_comparison, expired, incomplete_lock, incomplete_arbitration,
                          baseline, lock, comparison, good_lock, good_comparison])
    print(json.dumps({"mavenEvidenceRunId": run["runId"], "snapshotId": run["snapshotId"], "baseSha": run["baseSha"],
                      "headSha": run["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": repaired["headSha"], "resolvedFindings": sorted(ids)}))


EXPRESSION_RULES = ("SS-01-03-07", "SS-01-03-09", "SS-01-08-09")
OLD_EXPRESSIONS = JAVA + "OldExpressions.java"
NEW_EXPRESSIONS = JAVA + "NewExpressions.java"
GOOD_EXPRESSIONS = JAVA + "GoodExpressions.java"
ESCAPED_SEPARATOR = JAVA + "EscapedSeparator.java"
BAD_EXPRESSIONS = """package example;
class NewExpressions {
    void bad(int number,int delta) {
        Object value = "example";
        String cast = (String) value;
        Object view = (java.io.Serializable & CharSequence)/* note */value;
        print("left,right",/* punctuation , ) */cast);
        new Point(1,  2);
        if ((number = delta) > 0) {
            print("number", (number += delta));
        }
    }
    void print(Object left, Object right) {}
    record Point(int x, int y) {}
}
"""


def initialize_expressions(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    old = """package example;
class OldExpressions {
    int old(int left,int right) {
        return (Integer) (left = right);
    }
}
"""
    write(repo, OLD_EXPRESSIONS, old)
    base = commit(repo, "baseline expression issues", 90)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD_EXPRESSIONS, "\n" + old)
    write(repo, NEW_EXPRESSIONS, BAD_EXPRESSIONS)
    write(repo, GOOD_EXPRESSIONS, """package example;
@Deprecated(since = "17")
class GoodExpressions {
    void good(int value, int step) {
        Object boxed = 1;
        Integer cast = (/* comment ) */Integer)boxed;
        var point = new java.awt.Point(value,
                step);
        for (int i = 0; i < 1; i += step) {
            point.setLocation(value, /* comment , ) */step);
        }
        value = step;
    }
}
""")
    write(repo, ESCAPED_SEPARATOR, r"""package example;
class EscapedSeparator {
    void check(int a, int b) {
        check(a\u002c b);
    }
}
""")
    return base, commit(repo, "add expression and spacing findings", 91)


def expression_rules(app, examples=None):
    base_release = app.snapshot()
    bindings = [binding(rule) for rule in EXPRESSION_RULES]
    trial = preview(app, base_release, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == len(bindings), trial)
    published = app.publish(base_release, bindings)
    first = app.runtime(app.scan())
    require(first["snapshotId"] == published["snapshotId"] and first["executedRuleCount"] == 3, first)
    fresh = first["newHits"]
    expected_lines = dict(zip(EXPRESSION_RULES, ([5, 6], [3, 7, 8], [9, 10])))
    for rule, lines in expected_lines.items():
        require(sorted(hit["evidence"][0]["startLine"] for hit in fresh if hit["ruleId"] == rule) == lines, fresh)
    require(first["createdFindingCount"] == 7 and all(hit["subjectPath"] == NEW_EXPRESSIONS for hit in fresh), first)
    require({hit["ruleId"] for hit in first["rawHits"] if hit["subjectPath"] == OLD_EXPRESSIONS
             and hit["findingDisposition"] == "NOT_DISPATCHED"} == set(EXPRESSION_RULES), first["rawHits"])
    require({row["ruleId"] for row in first["coverage"] if row["path"] == GOOD_EXPRESSIONS
             and row["status"] == "PASS"} == set(EXPRESSION_RULES), first["coverage"])
    require(any(row["path"] == ESCAPED_SEPARATOR and row["ruleId"] == EXPRESSION_RULES[1]
                and row["status"] == "NOT_COVERED" for row in first["coverage"]), first["coverage"])
    rescan = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(rescan["createdFindingCount"] == 0 and len(rescan["newHits"]) == len(fresh)
            and all(hit["findingDisposition"] == "EXISTING" for hit in rescan["newHits"]), rescan)
    fixed = (BAD_EXPRESSIONS.replace("number,int", "number, int").replace("(String) value", "(String)value")
             .replace("(java.io.Serializable & CharSequence)/* note */value",
                      "/* note */(java.io.Serializable & CharSequence)value")
             .replace('",/* punctuation', '", /* punctuation').replace("(1,  2)", "(1, 2)")
             .replace("        if ((number = delta) > 0) {", "        number = delta;\n        if (number > 0) {")
             .replace('            print("number", (number += delta));',
                      '            number += delta;\n            print("number", number);'))
    write(app.repo, NEW_EXPRESSIONS, fixed)
    commit(app.repo, "correct expression structure and spacing", 92)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and len(repaired["rawHits"]) == len(EXPRESSION_RULES), repaired)
    ids = {hit["findingId"] for hit in fresh}
    resolved = app.call(REPO + "/findings?includeResolved=true")["items"]
    require({row["findingId"] for row in resolved} == ids and all(
        row["status"] == "RESOLVED" and row["resolvedRunId"] == repaired["runId"] for row in resolved), resolved)
    histories = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == repaired["runId"]
                    for row in item["history"]) for item in histories), histories)
    record_batch(examples, "rule-executors-07-expressions.json", trial, first, rescan, repaired, histories)
    print(json.dumps({"expressionRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": rescan["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": repaired["headSha"],
                      "resolvedFindings": sorted(ids)}))


MEMBER_RULES = ("SS-01-04-01", "SS-01-04-02")
OLD_MEMBERS = JAVA + "OldMembers.java"
NEW_MEMBERS = JAVA + "NewMembers.java"
GOOD_MEMBERS = JAVA + "GoodMembers.java"
UNKNOWN_MEMBERS = JAVA + "UnknownMembers.java"
BAD_MEMBERS = """package example;
class NewMembers extends GenericParent<String> {
    @Marker.Override
    public String convert(String value) {
        return value;
    }
    public void run() {}

    int invoke(GenericParent<?> parent) {
        int limit = parent.LIMIT;
        return limit + (parent).staticCall();
    }
}
class Marker {
    @interface Override {}
}
"""


def initialize_members(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    old = """package example;
class OldMembers implements Runnable {
    static int limit = 2;
    int old(OldMembers owner) { return owner.limit; }
    public void run() {}
}
"""
    write(repo, OLD_MEMBERS, old)
    write(repo, JAVA + "GenericParent.java", """package example;
public abstract class GenericParent<T> implements Runnable {
    public static int LIMIT = 2;
    public static int staticCall() { return 1; }
    public abstract T convert(T value);
    private int helper() { return 0; }
}
""")
    base = commit(repo, "baseline generic parent and existing violations", 51)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD_MEMBERS, "\n" + old)
    write(repo, NEW_MEMBERS, BAD_MEMBERS)
    write(repo, GOOD_MEMBERS, """package example;
import static example.GenericParent.staticCall;

class GoodMembers extends GenericParent<String> {
    @java.lang.Override
    public String convert(String value) { return value; }
    @Override
    public void run() {}
    public int convert(int value) { return value; }
    public int helper() { return GenericParent.LIMIT + staticCall(); }
}
class GoodStatic extends GenericParent<String> {
    @Override
    public String convert(String value) { return value; }
    @Override
    public void run() {}
    public static int staticCall() { return 2; }
}
""")
    write(repo, UNKNOWN_MEMBERS, """package example;
class UnknownMembers extends external.ExternalParent {
    void reopen() {}
    int access(external.ExternalParent parent) { return parent.limit; }
}
""")
    return base, commit(repo, "introduce instance access and unannotated overrides", 52)


def member_rules(app, examples=None):
    initial = app.snapshot()
    bindings = [binding(rule) for rule in MEMBER_RULES]
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    released = app.publish(initial, bindings)
    first = app.runtime(app.scan())
    require(first["snapshotId"] == released["snapshotId"] and first["executedRuleCount"] == 2, first)
    fresh = first["newHits"]
    require(first["createdFindingCount"] == 4 and all(hit["subjectPath"] == NEW_MEMBERS for hit in fresh),
            {"coverage": first["coverage"], "hits": fresh})
    for rule, markers in zip(MEMBER_RULES, (("parent.LIMIT", "(parent).staticCall()"), ("@Marker.Override", "void run()"))):
        evidence = [hit["evidence"][0]["anchorText"] for hit in fresh if hit["ruleId"] == rule]
        require(len(evidence) == 2 and all(any(marker in line for line in evidence) for marker in markers), evidence)
    require({hit["ruleId"] for hit in first["rawHits"] if hit["subjectPath"] == OLD_MEMBERS
             and hit["findingDisposition"] == "NOT_DISPATCHED"} == set(MEMBER_RULES), first["rawHits"])
    for path, status in ((GOOD_MEMBERS, "PASS"), (UNKNOWN_MEMBERS, "NOT_COVERED")):
        require({row["ruleId"] for row in first["coverage"] if row["path"] == path and row["status"] == status}
                == set(MEMBER_RULES), first["coverage"])
    rescan = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(rescan["createdFindingCount"] == 0 and len(rescan["newHits"]) == 4
            and all(hit["findingDisposition"] == "EXISTING" for hit in rescan["newHits"]), rescan)
    fixed = (BAD_MEMBERS.replace("@Marker.Override", "@java.lang.Override").replace("    public void run()", "    @Override\n    public void run()")
             .replace("parent.LIMIT", "GenericParent.LIMIT").replace("(parent).staticCall()", "GenericParent.staticCall()"))
    write(app.repo, NEW_MEMBERS, fixed)
    commit(app.repo, "use type qualifiers and annotate real overrides", 53)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and len(repaired["rawHits"]) == 2, repaired)
    ids = {hit["findingId"] for hit in fresh}
    resolved = app.call(REPO + "/findings?includeResolved=true")["items"]
    require({row["findingId"] for row in resolved} == ids and all(
        row["status"] == "RESOLVED" and row["resolvedRunId"] == repaired["runId"] for row in resolved), resolved)
    histories = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == repaired["runId"]
                    for row in item["history"]) for item in histories), histories)
    record_batch(examples, "rule-executors-08-members.json", trial, first, rescan, repaired, histories)
    print(json.dumps({"memberRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": rescan["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": repaired["headSha"],
                      "resolvedFindings": sorted(ids)}))


VALUE_RULES = ("SS-01-05-01", "SS-01-06-02")
OLD_VALUES = JAVA + "OldValues.java"
NEW_VALUES = JAVA + "NewValues.java"
GOOD_VALUES = JAVA + "GoodValues.java"
UNKNOWN_VALUES = JAVA + "UnknownValues.java"
BAD_VALUES = """package example;
import java.text.SimpleDateFormat;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeFormatterBuilder;
import java.util.List;
import java.util.Map;

class NewValues {
    static final String YEAR = "YYYY";
    Object[] patterns() {
        return new Object[]{DateTimeFormatter.ofPattern(YEAR + "-MM-dd"),
                new DateTimeFormatterBuilder().appendPattern("''YYYY"),
                new SimpleDateFormat("YYYY-MM-dd")};
    }
    <L extends List<Integer>> boolean check(L list, Map<String, Long> scores) {
        return list.size() == 0 || 0 < scores.size() || scores.size() <= 0L;
    }
}
"""


def initialize_values(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    old = """package example;
import java.text.SimpleDateFormat;
import java.util.Collection;
class OldValues {
    Object oldDate() { return new SimpleDateFormat("YYYY-MM-dd"); }
    boolean oldEmpty(Collection<?> values) { return values.size() != 0; }
}
"""
    write(repo, OLD_VALUES, old)
    base = commit(repo, "baseline date pattern and collection issues", 55)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, OLD_VALUES, "\n" + old)
    write(repo, NEW_VALUES, BAD_VALUES)
    write(repo, GOOD_VALUES, """package example;
import java.text.SimpleDateFormat;
import java.time.format.DateTimeFormatter;
import java.util.List;
class GoodValues {
    int size() { return 1; }
    static Object ofPattern(String ignored) { return new Object(); }
    Object[] formats() {
        return new Object[]{new SimpleDateFormat("yyyy-MM-dd"),
                DateTimeFormatter.ofPattern("yyyy 'YYYY'"), ofPattern("YYYY")};
    }
    boolean emptiness(List<String> list, String name, String[] names) {
        return list.isEmpty() || size() == 0 || name.length() == 0 || names.length == 0;
    }
}
""")
    write(repo, UNKNOWN_VALUES, """package example;
import java.time.format.DateTimeFormatter;
class UnknownValues {
    Object format(String pattern) { return DateTimeFormatter.ofPattern(pattern); }
    boolean empty(external.Missing values) { return values.size() == 0; }
}
""")
    return base, commit(repo, "introduce pattern and emptiness findings", 56)


def value_rules(app, examples=None):
    initial = app.snapshot()
    bindings = [binding(rule) for rule in VALUE_RULES]
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    released = app.publish(initial, bindings)
    first = app.runtime(app.scan())
    require(first["snapshotId"] == released["snapshotId"] and first["executedRuleCount"] == 2, first)
    fresh = first["newHits"]
    require(first["createdFindingCount"] == 6 and all(hit["subjectPath"] == NEW_VALUES for hit in fresh),
            {"coverage": first["coverage"], "hits": fresh})
    for rule, lines in zip(VALUE_RULES, ([11, 12, 13], [16, 16, 16])):
        require(sorted(hit["evidence"][0]["startLine"] for hit in fresh if hit["ruleId"] == rule) == lines, fresh)
    require({hit["ruleId"] for hit in first["rawHits"] if hit["subjectPath"] == OLD_VALUES
             and hit["findingDisposition"] == "NOT_DISPATCHED"} == set(VALUE_RULES), first["rawHits"])
    for path, status in ((GOOD_VALUES, "PASS"), (UNKNOWN_VALUES, "NOT_COVERED")):
        require({row["ruleId"] for row in first["coverage"] if row["path"] == path and row["status"] == status}
                == set(VALUE_RULES), first["coverage"])
    rescan = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(rescan["createdFindingCount"] == 0 and len(rescan["newHits"]) == 6
            and all(hit["findingDisposition"] == "EXISTING" for hit in rescan["newHits"]), rescan)
    fixed = BAD_VALUES.replace("YYYY", "yyyy").replace("list.size() == 0 || 0 < scores.size() || scores.size() <= 0L",
                                                       "list.isEmpty() || !scores.isEmpty() || scores.isEmpty()")
    write(app.repo, NEW_VALUES, fixed)
    commit(app.repo, "fix date year patterns and collection checks", 57)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and len(repaired["rawHits"]) == 2, repaired)
    ids = {hit["findingId"] for hit in fresh}
    resolved = app.call(REPO + "/findings?includeResolved=true")["items"]
    require({row["findingId"] for row in resolved} == ids and all(
        row["status"] == "RESOLVED" and row["resolvedRunId"] == repaired["runId"] for row in resolved), resolved)
    histories = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == repaired["runId"]
                    for row in item["history"]) for item in histories), histories)
    record_batch(examples, "rule-executors-09-values.json", trial, first, rescan, repaired, histories)
    print(json.dumps({"valueRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": rescan["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": repaired["headSha"],
                      "resolvedFindings": sorted(ids)}))


CI_RULES = ("SS-03-01-04", "SS-03-01-10", "SS-03-01-11")
CI_SUBJECT = "app-web/src/test/java/example/ContractTest.java"


def initialize_ci_evidence(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    write(repo, CI_SUBJECT, "package example; class ContractTest { int revision = 1; }\n")
    base = commit(repo, "baseline CI test subject", 1)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, CI_SUBJECT, "package example; class ContractTest { int revision = 2; }\n")
    return base, commit(repo, "change CI test subject", 2)


def ci_reports(case):
    repeat, prepare, cleanup = CI_RULES

    def run(job, outcome="PASSED", **extra):
        return {"jobId": job, "artifact": "archive://fixture/ci/" + job, "isolated": True, "outcome": outcome,
                "controlledInputSha256": "a" * 64, "assertionResultSha256": "b" * 64, **extra}

    def record(key, digest="e"):
        return {"table": "fixture.orders", "key": key, "rowSha256": digest * 64}

    def inventory(job, exit, after):
        return {"jobId": job, "artifact": "archive://fixture/ci/" + job, "isolated": True, "exit": exit,
                "inventoryScopeRef": "fixture://orders", "inventoryComplete": True, "before": [record("seed")],
                "after": after}

    report = {"testCase": case, "scenario": "controlled unit test", "inputBoundary": "known seed and external state",
              "assertion": "compare stable, attributable test results"}
    supported = {
        repeat: dict(report, isolationManifestRef="archive://fixture/controls",
                     executions=[run("repeat-1"), run("repeat-2")]),
        prepare: dict(report, cleanExecution=run("fixture-clean", initialTargetRows=0, initialTargetRowsVerified=True,
                                                 fixturePreparation="PROGRAM", fixtureRef="ci://fixture-loader")),
        cleanup: dict(report, testDataMarker="ORDER_TEST_", cleanupPlanRef="ci://cleanup-contract",
                      executions=[inventory("cleanup-normal", "NORMAL", [record("seed")]),
                                  inventory("cleanup-failure", "FAILURE", [record("seed"), record("ORDER_TEST_41")])]),
    }
    violations = {
        repeat: dict(supported[repeat], executions=[run("repeat-3"), run("repeat-4", outcome="ASSERTION_FAILURE")]),
        prepare: dict(supported[prepare], cleanExecution=run("fixture-empty", outcome="ASSERTION_FAILURE",
                      initialTargetRows=0, initialTargetRowsVerified=True, fixturePreparation="PROGRAM",
                      fixtureRef="ci://fixture-loader", missingFixtureRef="ci://absent-row"),
                      prepopulatedExecution=run("fixture-full", initialTargetRows=1, initialTargetRowsVerified=True)),
        cleanup: dict(supported[cleanup], executions=[inventory("cleanup-normal", "NORMAL", [record("seed")]),
                      inventory("cleanup-failure", "FAILURE", [record("seed", "f"), record("unmarked-order")])]),
    }
    unconfirmed = {
        repeat: dict(supported[repeat], executions=[run("repeat-4", outcome="INFRASTRUCTURE_FAILURE"), run("repeat-5")]),
        prepare: dict(violations[prepare], cleanExecution=dict(violations[prepare]["cleanExecution"],
                                                              initialTargetRowsVerified=False)),
        cleanup: dict(supported[cleanup], executions=supported[cleanup]["executions"][:1]),
    }
    return supported, violations, unconfirmed


def ci_evidence_rules(app, examples=None):
    case = "ContractTest.createsOrder"
    environment = "controlled-ci"
    original = app.snapshot()
    bindings = [dict(binding(rule), parameters={"evidenceSubject": CI_SUBJECT, "evidenceEnvironment": environment,
                                               "evidenceTarget": case}) for rule in CI_RULES]
    trial = preview(app, original, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 3, trial)
    release = app.publish(original, bindings)
    supported, violations, unconfirmed = ci_reports(case)
    collected_at = datetime.now(timezone.utc).isoformat()

    def submit(rule, material, head=None, expected=201, token=None, **changes):
        body = {"ruleId": rule, "ruleVersion": "1.7.0", "moduleKey": APP_WEB, "headSha": head or app.head,
                "subjectPath": CI_SUBJECT, "environment": environment, "sourceRef": "archive://fixture/ci/" + rule,
                "collectedAt": collected_at, "material": material, **changes}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=body, **options)

    def decisions(run):
        return {row["ruleId"]: row["status"] for row in run["evidenceReviews"]}

    missing = app.runtime(app.scan())
    require(decisions(missing) == dict.fromkeys(CI_RULES, "NOT_COVERED"), missing["coverage"])
    for rule in CI_RULES:
        submit(rule, supported[rule], expected=400, ruleVersion="1.6.0")
        submit(rule, supported[rule], expected=403, token=DEV)
        submit(rule, supported[rule], environment="another-ci")
    require(app.runtime(app.scan())["runId"] == missing["runId"], "错误环境的报告不能影响运行")

    insufficient_reports = [submit(rule, unconfirmed[rule]) for rule in CI_RULES]
    unknown = app.runtime(app.scan())
    require(decisions(unknown) == dict.fromkeys(CI_RULES, "NOT_COVERED") and not unknown["newHits"], unknown["coverage"])
    baselines = [submit(rule, supported[rule], app.base) for rule in CI_RULES]
    failures = [submit(rule, violations[rule]) for rule in CI_RULES]
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 3
            and decisions(first) == dict.fromkeys(CI_RULES, "HIT"), first)
    ids = {hit["findingId"] for hit in first["newHits"]}
    require({hit["ruleId"] for hit in first["newHits"]} == set(CI_RULES), first["newHits"])
    for rule, report in zip(CI_RULES, failures):
        hit = next(hit for hit in first["newHits"] if hit["ruleId"] == rule)
        require(report["evidenceId"] in hit["details"]["evidenceIds"] and hit["subjectPath"] == CI_SUBJECT, hit)
        require(app.call(REPO + "/evidence/" + report["evidenceId"])["material"] == violations[rule], report)
    rescan = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(rescan["createdFindingCount"] == 0 and {hit["findingId"] for hit in rescan["newHits"]} == ids, rescan)
    write(app.repo, CI_SUBJECT, "package example; class ContractTest { int revision = 3; }\n")
    fixed = commit(app.repo, "fix the tested contracts", 3)
    missing_recheck = app.runtime(app.scan())
    require(decisions(missing_recheck) == dict.fromkeys(CI_RULES, "NOT_COVERED"), missing_recheck["coverage"])
    require(all(app.call("/findings/" + finding)["status"] != "RESOLVED" for finding in ids), missing_recheck["runId"])
    fixed_reports = [submit(rule, supported[rule], fixed) for rule in CI_RULES]
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and repaired["status"] == "COMPLETE"
            and decisions(repaired) == dict.fromkeys(CI_RULES, "PASS"), repaired["coverage"])
    histories = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(row["action"] == "RECHECK_RESOLVED" and row["runId"] == repaired["runId"]
                        for row in item["history"]) for item in histories), histories)
    record_batch(examples, "rule-executors-10-ci-evidence.json", trial, first, rescan, repaired, histories,
                 insufficientEvidenceRun={k: unknown[k] for k in ("runId", "headSha", "status", "evidenceReviews")},
                 missingRecheckRun={k: missing_recheck[k] for k in ("runId", "headSha", "status", "evidenceReviews")},
                 reports=[*insufficient_reports, *baselines, *failures, *fixed_reports])
    print(json.dumps({"ciEvidenceRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": rescan["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": repaired["headSha"], "resolvedFindings": sorted(ids)}))


OPERATIONAL_RULES = ("SS-03-01-08", "SS-03-01-14", "SS-06-03-03")
OPERATIONAL_SUBJECTS = ("app-web/src/test/java/example/QualityTest.java", "app-web/ci/handoff.yml",
                        "app-web/deploy/java-options.txt")


def initialize_operational_evidence(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    baseline = ("package example; class QualityTest {}\n", "stage: review\n", "-XX:+HeapDumpOnOutOfMemoryError\n")
    changed = ("package example; class QualityTest { int candidate = 2; }\n",
               "stage: candidate\n", "-XX:-HeapDumpOnOutOfMemoryError\n")
    for path, content in zip(OPERATIONAL_SUBJECTS, baseline):
        write(repo, path, content)
    base = commit(repo, "baseline operational evidence subjects", 4)
    git(repo, "switch", "-qc", "demo/review")
    for path, content in zip(OPERATIONAL_SUBJECTS, changed):
        write(repo, path, content)
    return base, commit(repo, "change quality and runtime subjects", 5)


def operational_evidence_rules(app, examples=None):
    coverage_id, handoff_id, heap_id = OPERATIONAL_RULES
    environment = "controlled-quality"
    targets = dict(zip(OPERATIONAL_RULES, ("CORE", "qa-intake", "example-process")))
    subjects = dict(zip(OPERATIONAL_RULES, OPERATIONAL_SUBJECTS))
    bindings = [dict(binding(rule), parameters={"evidenceSubject": subjects[rule], "evidenceEnvironment": environment,
                                               "evidenceTarget": targets[rule]}) for rule in OPERATIONAL_RULES]
    initial = app.snapshot()
    invalid = dict(bindings[0], parameters=dict(bindings[0]["parameters"], evidenceTarget="WRONG"))
    require(preview(app, initial, [invalid])["conflicts"], "预览必须校验覆盖率范围")
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 3, trial)
    released = app.publish(initial, bindings)
    now = datetime.now(timezone.utc)
    earlier = now - timedelta(hours=3)
    window = now - timedelta(hours=2)
    late = now - timedelta(hours=1)
    core = {"coverageScope": "CORE", "scenario": "module coverage threshold", "inputBoundary": "registered module",
            "assertion": "enough statement and branch coverage", "jobId": "coverage-13", "artifact": "archive://fixture/cov",
            "inventoryRef": "quality://fixture/module-set", "measurementTool": "fixture coverage", "inventoryComplete": True,
            "statementMeasurement": "STATEMENT", "statements": {"covered": 100, "total": 100},
            "branches": {"covered": 100, "total": 100}}
    handoff = {"releaseGate": targets[handoff_id], "handoffRef": "qa://fixture/handoff", "handoffAt": window.isoformat(),
               "pipelineHistoryRef": "archive://fixture/pipeline-history", "historyCompleteThroughHandoff": True,
               "successfulUnitTest": {"jobId": "unit-12", "artifact": "archive://fixture/test",
                                      "completedAt": earlier.isoformat()}}
    directory = {"path": "/fixture/dump", "inspectionRef": "archive://fixture/directory",
                 "capacityPolicyRef": "ops://fixture/required-dump-capacity", "writableByProcess": True,
                 "restrictedToAuthorizedReaders": True, "availableBytes": 4096, "requiredBytes": 4096}
    heap = {"instance": targets[heap_id], "jvmVersion": "17", "observationMethod": "LIVE_JVM",
            "observationRef": "archive://fixture/runtime-parameters", "heapDumpOnOutOfMemoryError": True,
            "targetDirectory": directory}
    passing = dict(zip(OPERATIONAL_RULES, (core, handoff, heap)))
    failing = {
        coverage_id: dict(core, branches={"covered": 99, "total": 100}),
        handoff_id: dict(handoff, successfulUnitTest=dict(handoff["successfulUnitTest"], completedAt=late.isoformat())),
        heap_id: dict(heap, heapDumpOnOutOfMemoryError=False),
    }
    incomplete = {
        coverage_id: dict(core, statementMeasurement="LINE"),
        handoff_id: dict(failing[handoff_id], historyCompleteThroughHandoff=False),
        heap_id: dict(heap, observationMethod="STARTUP_TEMPLATE"),
    }

    def submit(rule, material, head=None, expected=201, **changes):
        report = {"ruleId": rule, "ruleVersion": "1.7.0", "moduleKey": APP_WEB, "headSha": head or app.head,
                  "subjectPath": subjects[rule], "environment": environment, "sourceRef": "archive://fixture/" + rule,
                  "collectedAt": now.isoformat(), "validUntil": (now + timedelta(hours=1)).isoformat(), "material": material}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data={**report, **changes})

    def decisions(run):
        return {row["ruleId"]: row["status"] for row in run["evidenceReviews"]}

    missing = app.runtime(app.scan())
    require(decisions(missing) == dict.fromkeys(OPERATIONAL_RULES, "NOT_COVERED"), missing["coverage"])
    for rule in OPERATIONAL_RULES:
        submit(rule, passing[rule], expected=400, ruleVersion="1.6.0")

    variants = []
    for percentage, status in ((69, "HIT"), (70, "PASS")):
        general = dict(core, coverageScope="GENERAL", statements={"covered": percentage, "total": 100})
        variant = submit(coverage_id, general)
        require(variant["status"] == status, variant)
        variants.append(variant)
    require(app.runtime(app.scan())["runId"] == missing["runId"], "普通范围的覆盖率不能关闭核心模块问题")

    insufficient = [submit(rule, incomplete[rule]) for rule in OPERATIONAL_RULES]
    unknown = app.runtime(app.scan())
    require(decisions(unknown) == dict.fromkeys(OPERATIONAL_RULES, "NOT_COVERED") and not unknown["newHits"],
            unknown["coverage"])
    baselines = [submit(rule, passing[rule], app.base) for rule in OPERATIONAL_RULES]
    failures = [submit(rule, failing[rule]) for rule in OPERATIONAL_RULES]
    first = app.runtime(app.scan())
    require(first["snapshotId"] == released["snapshotId"] and first["createdFindingCount"] == 3
            and decisions(first) == dict.fromkeys(OPERATIONAL_RULES, "HIT"), first)
    fresh = {hit["ruleId"]: hit for hit in first["newHits"]}
    require(set(fresh) == set(OPERATIONAL_RULES), fresh)
    for rule, report in zip(OPERATIONAL_RULES, failures):
        require(fresh[rule]["subjectPath"] == subjects[rule] and report["evidenceId"] in fresh[rule]["details"]["evidenceIds"], fresh[rule])
    ids = {hit["findingId"] for hit in fresh.values()}
    rescan = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(rescan["createdFindingCount"] == 0 and {hit["findingId"] for hit in rescan["newHits"]} == ids, rescan)

    for path in OPERATIONAL_SUBJECTS:
        write(app.repo, path, (app.repo / path).read_text(encoding="utf-8").replace("candidate", "approved")
              .replace("-XX:-Heap", "-XX:+Heap") + "\n")
    fixed = commit(app.repo, "apply quality and runtime fixes", 6)
    missing_recheck = app.runtime(app.scan())
    require(decisions(missing_recheck) == dict.fromkeys(OPERATIONAL_RULES, "NOT_COVERED")
            and all(app.call("/findings/" + finding)["status"] != "RESOLVED" for finding in ids), missing_recheck["coverage"])
    mapped = dict(core, statementMeasurement="LINE",
                  statementMapping={"covered": 100, "total": 100, "mappingRef": "quality://line-statement-map",
                                    "verified": True})
    fixed_reports = [submit(coverage_id, mapped, fixed), submit(handoff_id, handoff, fixed), submit(heap_id, heap, fixed)]
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and repaired["status"] == "COMPLETE"
            and decisions(repaired) == dict.fromkeys(OPERATIONAL_RULES, "PASS"), repaired["coverage"])
    history = [app.call("/findings/" + finding) for finding in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in history), history)
    record_batch(examples, "rule-executors-11-operational-evidence.json", trial, first, rescan, repaired, history,
                 incompleteRun={k: unknown[k] for k in ("runId", "headSha", "status", "evidenceReviews")},
                 missingRecheckRun={k: missing_recheck[k] for k in ("runId", "headSha", "status", "evidenceReviews")},
                 reports=[*variants, *insufficient, *baselines, *failures, *fixed_reports])
    print(json.dumps({"operationalRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": rescan["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": repaired["headSha"], "resolvedFindings": sorted(ids)}))


def run_songshan(example=None, batch_examples=None):
    with tempfile.TemporaryDirectory(prefix="procheck-songshan-") as directory:
        app = Cloud(Path(directory), initializer=initialize,
                    extra_environment={"PROCHECK_DEMO_SECOND_DEV_TOKEN": DEV_SECOND})
        try:
            app.start()
            verify_runtime_catalog(app)
            first_batch(app, example)
            control_and_type_edges(app)
            mapping_deduplication(app)
            expired_exception(app)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-declarations-") as directory:
        app = Cloud(Path(directory), initializer=initialize_declarations)
        try:
            app.start()
            declaration_rules(app, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-evidence-") as directory:
        app = Cloud(Path(directory), initializer=initialize_declarations)
        try:
            app.start()
            evidence_rules(app, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-dates-") as directory:
        app = Cloud(Path(directory), initializer=initialize_dates)
        try:
            app.start()
            date_rules(app, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-packages-") as directory:
        app = Cloud(Path(directory), initializer=initialize_package_review)
        try:
            app.start()
            package_review(app, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-maven-") as directory:
        app = Cloud(Path(directory), initializer=initialize_maven_rules)
        try:
            app.start()
            maven_rules(app, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-maven-evidence-") as directory:
        app = Cloud(Path(directory), initializer=initialize_maven_evidence)
        try:
            app.start()
            maven_evidence_rules(app, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-expressions-") as directory:
        app = Cloud(Path(directory), initializer=initialize_expressions)
        try:
            app.start()
            expression_rules(app, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-members-") as directory:
        app = Cloud(Path(directory), initializer=initialize_members)
        try:
            app.start()
            member_rules(app, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-values-") as directory:
        app = Cloud(Path(directory), initializer=initialize_values)
        try:
            app.start()
            value_rules(app, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-ci-evidence-") as directory:
        app = Cloud(Path(directory), initializer=initialize_ci_evidence)
        try:
            app.start()
            ci_evidence_rules(app, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-operational-evidence-") as directory:
        app = Cloud(Path(directory), initializer=initialize_operational_evidence)
        try:
            app.start()
            operational_evidence_rules(app, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-review-checklists-") as directory:
        app = Cloud(Path(directory), initializer=review_checklist_fixture.initialize)
        try:
            app.start()
            review_checklist_fixture.review_checklists(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-naming-review-") as directory:
        app = Cloud(Path(directory), initializer=review_checklist_fixture.initialize_naming)
        try:
            app.start()
            review_checklist_fixture.naming_checklists(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-code-review-") as directory:
        app = Cloud(Path(directory), initializer=code_checklist_fixture.initialize)
        try:
            app.start()
            code_checklist_fixture.checklists(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-java-layout-") as directory:
        app = Cloud(Path(directory), initializer=layout_fixture.initialize)
        try:
            app.start()
            layout_fixture.layout_rules(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-java-punctuation-") as directory:
        app = Cloud(Path(directory), initializer=punctuation_fixture.initialize)
        try:
            app.start()
            punctuation_fixture.punctuation_rules(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-design-review-") as directory:
        app = Cloud(Path(directory), initializer=design_checklist_fixture.initialize)
        try:
            app.start()
            design_checklist_fixture.checklists(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-error-review-") as directory:
        app = Cloud(Path(directory), initializer=error_checklist_fixture.initialize)
        try:
            app.start()
            error_checklist_fixture.checklists(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-mysql-review-") as directory:
        app = Cloud(Path(directory), initializer=mysql_checklist_fixture.initialize,
                    extra_environment={"PROCHECK_DEMO_MYSQL": "true"})
        try:
            app.start()
            mysql_checklist_fixture.checklists(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-java-identifiers-") as directory:
        app = Cloud(Path(directory), initializer=identifier_fixture.initialize)
        try:
            app.start()
            identifier_fixture.checklists(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-java-method-order-") as directory:
        app = Cloud(Path(directory), initializer=method_order_fixture.initialize)
        try:
            app.start()
            method_order_fixture.method_order_rules(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-mysql-ddl-") as directory:
        app = Cloud(Path(directory), initializer=mysql_ddl_fixture.initialize,
                    extra_environment={"PROCHECK_DEMO_MYSQL": "true"})
        try:
            app.start()
            mysql_ddl_fixture.ddl_rules(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-logging-evidence-") as directory:
        app = Cloud(Path(directory), initializer=logging_evidence_fixture.initialize)
        try:
            app.start()
            logging_evidence_fixture.evidence(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-mysql-plan-evidence-") as directory:
        app = Cloud(Path(directory), initializer=mysql_plan_evidence_fixture.initialize,
                    extra_environment={"PROCHECK_DEMO_MYSQL": "true"})
        try:
            app.start()
            mysql_plan_evidence_fixture.evidence(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-java-logging-") as directory:
        app = Cloud(Path(directory), initializer=java_logging_fixture.initialize)
        try:
            app.start()
            java_logging_fixture.logging_rules(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-test-scope-") as directory:
        app = Cloud(Path(directory), initializer=test_scope_fixture.initialize)
        try:
            app.start()
            test_scope_fixture.verify_scope(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-mysql-constraints-") as directory:
        app = Cloud(Path(directory), initializer=mysql_constraint_fixture.initialize,
                    extra_environment={"PROCHECK_DEMO_MYSQL": "true"})
        try:
            app.start()
            mysql_constraint_fixture.verify_constraints(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-mysql-index-evidence-") as directory:
        app = Cloud(Path(directory), initializer=mysql_index_evidence_fixture.initialize,
                    extra_environment={"PROCHECK_DEMO_MYSQL": "true"})
        try:
            app.start()
            mysql_index_evidence_fixture.verify_index_evidence(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-mysql-query-evidence-") as directory:
        app = Cloud(Path(directory), initializer=mysql_query_evidence_fixture.initialize,
                    extra_environment={"PROCHECK_DEMO_MYSQL": "true"})
        try:
            app.start()
            mysql_query_evidence_fixture.verify_query_evidence(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-java-log-messages-") as directory:
        app = Cloud(Path(directory), initializer=java_log_message_fixture.initialize)
        try:
            app.start()
            java_log_message_fixture.verify_messages(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-production-logs-") as directory:
        app = Cloud(Path(directory), initializer=production_log_fixture.initialize)
        try:
            app.start()
            production_log_fixture.verify_production_logs(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-java-source-declarations-") as directory:
        app = Cloud(Path(directory), initializer=java_source_declarations_fixture.initialize)
        try:
            app.start()
            java_source_declarations_fixture.verify_declarations(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-java-api-contracts-") as directory:
        app = Cloud(Path(directory), initializer=java_api_contract_fixture.initialize)
        try:
            app.start()
            java_api_contract_fixture.verify_contracts(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-java-api-modernization-") as directory:
        app = Cloud(Path(directory), initializer=java_deprecated_fixture.initialize)
        try:
            app.start()
            java_deprecated_fixture.verify_deprecated(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-mysql-projection-") as directory:
        app = Cloud(Path(directory), initializer=mysql_projection_fixture.initialize,
                    extra_environment={"PROCHECK_DEMO_MYSQL": "true"})
        try:
            app.start()
            mysql_projection_fixture.verify_projection(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-java-switch-") as directory:
        app = Cloud(Path(directory), initializer=java_switch_fixture.initialize)
        try:
            app.start()
            java_switch_fixture.verify_switch(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-editor-format-") as directory:
        app = Cloud(Path(directory), initializer=editor_format_fixture.initialize)
        try:
            app.start()
            editor_format_fixture.verify_format(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()
    with tempfile.TemporaryDirectory(prefix="procheck-java-iteration-") as directory:
        app = Cloud(Path(directory), initializer=java_iteration_fixture.initialize)
        try:
            app.start()
            java_iteration_fixture.verify_iteration(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-java-layout-") as directory:
        app = Cloud(Path(directory), initializer=java_layout_fixture.initialize)
        try:
            app.start()
            java_layout_fixture.verify_layout(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-java-indent-") as directory:
        app = Cloud(Path(directory), initializer=java_indent_fixture.initialize)
        try:
            app.start()
            java_indent_fixture.verify_indent(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-calendar-evidence-") as directory:
        app = Cloud(Path(directory), initializer=calendar_evidence_fixture.initialize)
        try:
            app.start()
            calendar_evidence_fixture.verify_calendar(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-collection-evidence-") as directory:
        app = Cloud(Path(directory), initializer=collection_evidence_fixture.initialize)
        try:
            app.start()
            collection_evidence_fixture.verify_collections(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-java-camel-") as directory:
        app = Cloud(Path(directory), initializer=java_camel_fixture.initialize)
        try:
            app.start()
            java_camel_fixture.verify_camel(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-object-contracts-") as directory:
        app = Cloud(Path(directory), initializer=object_contract_fixture.initialize,
                    extra_environment=object_contract_fixture.CI_ENVIRONMENT)
        try:
            app.start()
            object_contract_fixture.verify_objects(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-collection-behavior-") as directory:
        app = Cloud(Path(directory), initializer=collection_behavior_fixture.initialize)
        try:
            app.start()
            collection_behavior_fixture.verify_behavior(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-error-code-evidence-") as directory:
        app = Cloud(Path(directory), initializer=error_code_fixture.initialize)
        try:
            app.start()
            error_code_fixture.verify_codes(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-error-delivery-") as directory:
        app = Cloud(Path(directory), initializer=error_delivery_fixture.initialize)
        try:
            app.start()
            error_delivery_fixture.verify_delivery(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-transaction-result-") as directory:
        app = Cloud(Path(directory), initializer=transaction_result_fixture.initialize)
        try:
            app.start()
            transaction_result_fixture.verify_transaction(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-test-automation-") as directory:
        app = Cloud(Path(directory), initializer=test_automation_fixture.initialize)
        try:
            app.start()
            test_automation_fixture.verify_automation(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-air-") as directory:
        app = Cloud(Path(directory), initializer=air_evidence_fixture.initialize)
        try:
            app.start()
            air_evidence_fixture.verify_air(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-catch-review-") as directory:
        app = Cloud(Path(directory), initializer=catch_review_fixture.initialize)
        try:
            app.start()
            catch_review_fixture.verify_catches(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-layer-direction-") as directory:
        app = Cloud(Path(directory), initializer=layer_direction_fixture.initialize)
        try:
            app.start()
            layer_direction_fixture.verify_layers(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-orm-updates-") as directory:
        app = Cloud(Path(directory), initializer=orm_update_fixture.initialize)
        try:
            app.start()
            orm_update_fixture.verify_updates(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-maven-reactor-") as directory:
        app = Cloud(Path(directory), initializer=maven_reactor_fixture.initialize)
        try:
            app.start()
            maven_reactor_fixture.verify_reactor(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-library-release-") as directory:
        app = Cloud(Path(directory), initializer=library_release_fixture.initialize)
        try:
            app.start()
            library_release_fixture.verify_library_release(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-api-enum-") as directory:
        app = Cloud(Path(directory), initializer=api_enum_fixture.initialize)
        try:
            app.start()
            api_enum_fixture.verify_api_enum(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-library-dependency-") as directory:
        app = Cloud(Path(directory), initializer=library_dependency_fixture.initialize)
        try:
            app.start()
            library_dependency_fixture.verify_library_dependency(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-platform-dependency-") as directory:
        app = Cloud(Path(directory), initializer=platform_dependency_fixture.initialize)
        try:
            app.start()
            platform_dependency_fixture.verify_platform_dependency(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-http-routing-") as directory:
        app = Cloud(Path(directory), initializer=http_routing_fixture.initialize)
        try:
            app.start()
            http_routing_fixture.verify_http_routing(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-redirect-policy-") as directory:
        app = Cloud(Path(directory), initializer=redirect_policy_fixture.initialize)
        try:
            app.start()
            redirect_policy_fixture.verify_redirect_policy(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()

    with tempfile.TemporaryDirectory(prefix="procheck-request-boundary-") as directory:
        app = Cloud(Path(directory), initializer=request_boundary_fixture.initialize)
        try:
            app.start()
            request_boundary_fixture.verify_request_boundary(app, binding, preview, record_batch, batch_examples)
        finally:
            app.stop()


def self_review(base):
    head = git(ROOT, "rev-parse", "HEAD")
    base = git(ROOT, "rev-parse", base + "^{commit}")

    def snapshot(repo):
        git(ROOT, "clone", "-q", "--bare", "--no-local", str(ROOT), str(repo))
        git(repo, "update-ref", "refs/heads/main", base)
        git(repo, "update-ref", "refs/heads/demo/review", head)
        return base, head

    with tempfile.TemporaryDirectory(prefix="procheck-self-") as directory:
        app = Cloud(Path(directory), initializer=snapshot)
        try:
            app.start()
            app.publish(app.snapshot(), [binding(rule, None) for rule in sorted(RULE_IDS)])
            run = app.runtime(app.scan(), timeout=120)
            print(json.dumps({"selfReviewRunId": run["runId"], "baseSha": run["baseSha"], "headSha": run["headSha"],
                              "snapshotId": run["snapshotId"], "status": run["status"],
                              "rawHits": len(run["rawHits"]), "newHits": len(run["newHits"]),
                              "coverageGaps": sum(c["status"] == "NOT_COVERED" for c in run["coverage"])}))
            require(run["executedRuleCount"] == 4 and not any(c["status"] == "ERROR" for c in run["coverage"]),
                    [c for c in run["coverage"] if c["status"] == "ERROR"])
            require(not run["newHits"], [{"rule": h["ruleId"], "path": h["subjectPath"],
                    "line": h["evidence"][0]["startLine"], "anchor": h["evidence"][0]["anchorText"]} for h in run["newHits"]])
        finally:
            app.stop()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_mutually_exclusive_group()
    modes.add_argument("--self-review", metavar="BASE_SHA", help="Review this repository's committed Java diff using the four rules")
    modes.add_argument("--example", type=Path, help="Save the tested snapshot, findings and recheck as JSON")
    cli.add_argument("--batch-examples", type=Path, help="Save the rule executor batch acceptance responses in a directory")
    options = cli.parse_args()
    if options.self_review:
        self_review(options.self_review)
    else:
        run_songshan(options.example, options.batch_examples)
