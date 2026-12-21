"""Run the packaged cloud against real Git commits and verify the HTTP contract."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
from collections import deque
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from init import (API, BASE_CONTROLLER, BASE_POM, BASE_XML, CONTROLLER, JDBC, MAPPER, POM, REPLACE_JAR,
                  WRAPPER, commit, dependency, fix, git, initialize, jar, write)

ROOT = Path(__file__).resolve().parents[2]
JAR = ROOT / "C/cloud/app/target/pro-check-cloud.jar"
REPO = "/repositories/repo-demo"
ADMIN = "local-verification-admin"
DEV = "local-verification-dev"
PRODUCT = "local-verification-product"
HOOK = "local-verification-hook"
SET = {
    "CR-03.mvc-path-suffix", "CR-07.mybatis-mapper-statement", "CR-08.java-empty-catch",
    "CR-09.util-internal-import", "CR-10.maven-direct-dependency", "CR-11.committed-jar",
}


def require(value, subject):
    if not value:
        raise AssertionError(subject)


def java_executable():
    # On Windows a PATH shim may start a second Java process, which must not outlive this test.
    output = subprocess.run(["java", "-XshowSettings:properties", "-version"], check=True,
                            capture_output=True, text=True, errors="replace").stderr
    for line in output.splitlines():
        key, _, value = line.strip().partition(" = ")
        if key == "java.home":
            return Path(value) / "bin" / ("java.exe" if os.name == "nt" else "java")
    raise RuntimeError("无法从 java -version 确定 JDK")


class Cloud:
    def __init__(self, directory, initializer=initialize, extra_environment=None):
        self.repo = directory / "fixture"
        self.base, self.head = initializer(self.repo)
        self.directory = directory
        self.extra_environment = extra_environment or {}
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.process = None
        self.reader = None
        self.log = deque(maxlen=300)

    def start(self):
        env = {**os.environ, "PROCHECK_DEMO_REPO": str(self.repo), "PROCHECK_DATA_DIR": str(self.directory / "data"),
               "PROCHECK_DEMO_ADMIN_TOKEN": ADMIN, "PROCHECK_DEMO_DEV_TOKEN": DEV,
               "PROCHECK_DEMO_PRODUCT_TOKEN": PRODUCT, "PROCHECK_GITLAB_WEBHOOK_TOKEN": HOOK,
               **self.extra_environment}
        self.process = subprocess.Popen([str(java_executable()), "-jar", str(JAR), "--spring.profiles.active=demo",
            "--server.port=" + str(self.port)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=ROOT,
            encoding="utf-8", errors="replace")
        stream = self.process.stdout
        self.reader = threading.Thread(target=lambda: self.log.extend(stream), daemon=True)
        self.reader.start()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and self.process.poll() is None:
            try:
                self.call("/me")
                return
            except (URLError, ConnectionError):
                time.sleep(0.2)
        raise AssertionError("".join(self.log))

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=15)
        if self.reader:
            self.reader.join(timeout=1)
            if not self.reader.is_alive():
                self.process.stdout.close()

    def call(self, path, token=ADMIN, method="GET", data=None, expected=200, headers=None):
        values = {} if token is None else {"Authorization": "Bearer " + token}
        if headers:
            values.update(headers)
        raw = None
        if data is not None:
            values["Content-Type"] = "application/json"
            raw = json.dumps(data).encode()
        req = Request(f"http://127.0.0.1:{self.port}/api/v1" + path, raw, values, method=method)
        try:
            with urlopen(req, timeout=10) as response:
                status = response.status
                result = json.load(response)
        except HTTPError as error:
            status = error.code
            result = json.load(error)
        acceptable = (expected,) if isinstance(expected, int) else expected
        require(status in acceptable, (path, status, expected, result))
        return result

    def scan(self):
        return self.call("/demo/scan", method="POST", expected=202)

    def runtime(self, accepted, timeout=35):
        path = "/runs/" + accepted["runId"]
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            run = self.call(path)
            if run["status"] not in {"QUEUED", "RUNNING"}:
                return run
            time.sleep(0.15)
        raise AssertionError("运行超时 " + path)

    def mine(self, token=DEV, history=False, limit=50):
        return self.call(f"/me/findings?repositoryId=repo-demo&includeResolved={str(history).lower()}&limit={limit}", token)

    def snapshot(self):
        return self.call(REPO + "/effective-rules?targetBranch=main")

    def publish(self, snapshot, bindings):
        return self.call(REPO + "/rule-releases", method="POST", data={
            "targetBranch": "main", "basedOnSnapshotId": snapshot["snapshotId"], "bindings": bindings,
        }, expected=201)


def main_flow(app, examples):
    for token, role in [(ADMIN, "admin"), (DEV, "dev"), (PRODUCT, "product")]:
        require(app.call("/me", token)["userId"] == f"demo-{role}", role)
    app.call("/me", None, expected=401)
    require(app.call("/repositories/resolve?remote=" + quote("git@gitlab.example.test:pro-check/demo-fixture.git"),
                     DEV)["repositoryId"] == "repo-demo", "SSH 仓库别名")
    current = app.snapshot()
    draft_path = REPO + "/rule-draft?targetBranch=main"
    draft = app.call(draft_path)
    app.call(draft_path, DEV, expected=403)
    draft_request = {key: draft[key] for key in ("basedOnSnapshotId", "draftVersion", "bindings")}
    app.call(draft_path, method="PUT", data=draft_request)
    app.call(draft_path, method="PUT", data=draft_request, expected=409)
    require(app.call(draft_path)["draftVersion"] == 1 and app.snapshot()["snapshotId"] == current["snapshotId"], "保存草稿")
    payload = {"targetBranch": "main", "basedOnSnapshotId": current["snapshotId"], "bindings": draft["bindings"]}
    preview = app.call(REPO + "/rule-releases/preview", method="POST", data=payload)
    mapper = next(r for r in preview["rules"] if "mybatis" in r["ruleId"])
    states = {r["moduleKey"]: r["canTrigger"] for r in mapper["moduleReadiness"]}
    require(states["ledger-mybatis"] and not states["ledger-jdbc"], states)
    released = app.publish(current, payload["bindings"])
    app.call(REPO + "/rule-releases", method="POST", data=payload, expected=409)
    require(app.call(draft_path)["draftVersion"] == 0, "匹配草稿发布后清理")
    event = {"object_kind": "merge_request", "project": {"id": 1}, "object_attributes": {"iid": 1, "head_sha": "ignored"}}
    headers = {"X-Gitlab-Token": HOOK, "X-Gitlab-Event": "Merge Request Hook"}
    app.call("/integrations/gitlab/webhook", None, "POST", event, expected=401, headers={"X-Gitlab-Token": "wrong"})
    queued = app.call("/integrations/gitlab/webhook", None, "POST", event, expected=202, headers=headers)
    require(app.scan()["runId"] == queued["runId"], "重复事件")
    before = app.runtime(queued)
    require(before["status"] == "PARTIAL", (before["status"], before["reason"]))
    require((before["baseSha"], before["headSha"], before["snapshotId"]) ==
            (app.base, app.head, released["snapshotId"]), "固定 Git/规则快照")
    require(before["executedRuleCount"] == 6 and len(before["newHits"]) == 6 and
            {h["ruleId"] for h in before["newHits"]} == SET, before["newHits"])
    require(sum(h["ruleId"].startswith("CR-03") for h in before["rawHits"]) == 2, "旧 MVC 路由仅为原始命中")
    require(any(c["moduleKey"] == "ledger-jdbc" and c["ruleId"].startswith("CR-07")
            and c["status"] == "NOT_TRIGGERED" for c in before["coverage"]), "JDBC 模块范围")
    require(any(c["path"] == WRAPPER and c["status"] == "NOT_TRIGGERED" for c in before["coverage"]), "路径例外")
    deps = app.call("/runs/" + before["runId"] + "/dependency-changes")
    data = {d["artifactId"]: d for d in deps["items"]}
    require(set(data) == {"blocked-lib", "approved-lib", "unrecorded-lib", "managed-lib", "external-version"}, data)
    require(data["blocked-lib"]["policyDecision"] == "DENIED" and data["approved-lib"]["policyDecision"] == "APPROVED"
            and data["unrecorded-lib"]["policyDecision"] == "REVIEW", data)
    require(data["managed-lib"]["before"]["version"] == "1.0" and data["managed-lib"]["after"]["version"] == "2.0"
            and "dependencyManagement" in data["managed-lib"]["versionBasis"], data["managed-lib"])
    require(data["external-version"]["versionCoverage"] == "NOT_COVERED" and
            data["external-version"]["after"]["declaredVersion"] == "${outside.version}", data["external-version"])
    ide = app.mine()
    findings = ide["items"]
    introduce = git(app.repo, "rev-parse", app.head + "^")
    require(len(findings) == 6 and all(f["assignmentCommitSha"] == introduce and f["assigneeId"] == "demo-dev"
                                     for f in findings), findings)
    route = next(f for f in findings if f["ruleId"].startswith("CR-03"))
    url = "/findings/" + route["findingId"]
    app.call(url, PRODUCT, expected=403)
    require(app.mine(PRODUCT)["items"] == [], "产品账号与开发结果隔离")
    anchor = route["evidence"][0]
    content = (app.repo / anchor["path"]).read_text(encoding="utf-8")
    require(hashlib.sha256(content.encode()).hexdigest() == anchor["fileDigest"] and
            content.splitlines()[anchor["startLine"] - 1].strip() == '@GetMapping("/list.do")', anchor)
    active_cursor = app.mine(limit=1)["nextCursor"]
    action = {"action": "ASSIGN", "targetUserId": "demo-dev", "expectedVersion": route["version"], "note": "评审确认手工指派"}
    assigned = app.call(url + "/actions", method="POST", data=action)
    app.call(url + "/actions", method="POST", data=action, expected=409)
    app.call(f"/me/findings?repositoryId=repo-demo&limit=1&cursor={active_cursor}", DEV, expected=409)
    report = app.call(url + "/actions", DEV, "POST", {
        "action": "REPORT_FALSE_POSITIVE", "expectedVersion": assigned["version"], "note": "请求核对依据"})
    app.call(url + "/actions", ADMIN, "POST", {"action": "REJECT_FEEDBACK", "expectedVersion": report["version"],
        "reviewedHeadSha": app.head, "note": "保留待办，依据真实快照"})
    write(app.repo, CONTROLLER, BASE_CONTROLLER)
    require(app.scan()["runId"] == before["runId"], "未提交的工作区改动")
    write(app.repo, CONTROLLER, content)
    fixed = fix(app.repo)

    request = app.call(url, DEV)["version"]
    await_rescan = app.call(url + "/actions", DEV, "POST",
        {"action": "REQUEST_RESCAN", "expectedVersion": request, "note": "修复已提交，请复验"})
    require(await_rescan["status"] == "AWAITING_RESCAN", "请求复扫")
    second = app.runtime({"runId": await_rescan["history"][-1]["runId"]})
    require(second["headSha"] == fixed and second["snapshotId"] == released["snapshotId"]
            and not second["newHits"], second["newHits"])
    history = app.mine(history=True)
    require(not app.mine()["items"] and len(history["items"]) == 6 and all(f["status"] == "RESOLVED"
            and f["resolvedHeadSha"] == fixed for f in history["items"]), history)
    require({f["findingId"] for f in history["items"]} == {f["findingId"] for f in findings}, "保持 findingId")
    history_item = app.call(url, DEV)
    require({"ASSIGN", "REQUEST_RESCAN", "RECHECK_RESOLVED"} <= {h["action"] for h in history_item["history"]}, history_item)
    if examples:
        examples.mkdir(parents=True, exist_ok=True)
        for filename, value in [("idea-findings.json", ide), ("dependency-changes.json", deps),
                                ("resolved-finding.json", history_item), ("idea-resolved.json", history)]:
            (examples / filename).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"baseSha": app.base, "headSha": app.head, "runId": before["runId"], "snapshotId": released["snapshotId"],
                      "fixedHeadSha": fixed, "fixedRunId": second["runId"], "findings": 6, "dependencies": len(data)}))
    app.stop()
    app.start()
    restarted = app.call(url, DEV)
    require(restarted == history_item, ("重启保留处理历史", restarted.get("status"), restarted.get("version")))
    require(app.scan()["runId"] == second["runId"], "重启保留当前运行和基线")


def separate_cases(app):
    write(app.repo, CONTROLLER, BASE_CONTROLLER.replace('    @GetMapping("/previous.do")', '\n\n    @GetMapping("/previous.do")'))
    write(app.repo, POM, BASE_POM.replace("<version>1</version>", "\n    <version>1</version>").replace(
        "<artifactId>managed-lib</artifactId>", "\n                <artifactId>managed-lib</artifactId>"))
    write(app.repo, JDBC, BASE_XML.replace("findOne", "jdbcOutside"))
    write(app.repo, REPLACE_JAR, jar("changed"))
    commit(app.repo, "Independent format, JDBC and replacement checks", 4)
    result = app.runtime(app.scan())
    require([hit["ruleId"] for hit in result["newHits"]] == ["CR-11.committed-jar"], result["newHits"])
    require(result["newHits"][0]["details"]["changeType"] == "REPLACED", result["newHits"])
    require(not result["dependencyChanges"], "纯格式变更不记录依赖")
    jar_finding, = app.mine()["items"]

    bindings = app.snapshot()
    disabled = [{**b, "enabled": False} if b["ruleId"] == "CR-11.committed-jar" else b for b in bindings["bindings"]]
    app.publish(bindings, disabled)
    (app.repo / REPLACE_JAR).unlink()
    write(app.repo, POM, BASE_POM.replace("</project>", """  <profiles><profile><id>demo</id><dependencies>
""" + dependency("profile-lib", "3") + """  </dependencies></profile></profiles>
</project>"""))
    write(app.repo, MAPPER, "<mapper><broken>")
    commit(app.repo, "Profile and failed parser with disabled JAR check", 5)
    partial = app.runtime(app.scan())
    require(partial["status"] == "PARTIAL" and any(c["status"] == "ERROR" and c["path"] == MAPPER for c in partial["coverage"]),
            partial["coverage"])
    profile, = partial["dependencyChanges"]
    require(profile["profile"] == "demo" and profile["conditional"] and profile["changeType"] == "ADDED", profile)
    require(app.call("/findings/" + jar_finding["findingId"])["status"] != "RESOLVED", "规则停用不能证明修复")

    app.publish(app.snapshot(), bindings["bindings"])
    write(app.repo, MAPPER, BASE_XML)
    write(app.repo, API, "package demo.ledger;\npublic interface VoucherMapper { int renamed(); }\n")
    write(app.repo, CONTROLLER, BASE_CONTROLLER.replace('"/previous.do"', '"${configured.route}"'))
    commit(app.repo, "Independent dynamic path and interface-only breakage", 6)
    rechecked = app.runtime(app.scan())
    require(any(c["status"] == "NOT_COVERED" and c["path"] == CONTROLLER for c in rechecked["coverage"]), "动态路由")
    require(app.call("/findings/" + jar_finding["findingId"])["status"] == "RESOLVED", "JAR 删除复验")
    mapper, = rechecked["newHits"]
    require(mapper["ruleId"].startswith("CR-07") and {e["path"] for e in mapper["evidence"]} == {API, MAPPER},
            "关联 Java 接口的变更位置")
    print("PASS profile, format-only POM, JDBC scope, JAR replacement/removal, disabled coverage, XML error, dynamic MVC, Mapper interface")


if __name__ == "__main__":
    from verify_songshan import run_songshan

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--examples", type=Path, help="Write real response samples to this directory")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="procheck-http-") as work:
        cloud = Cloud(Path(work))
        try:
            cloud.start()
            main_flow(cloud, args.examples)
            separate_cases(cloud)
        finally:
            cloud.stop()
    run_songshan()
