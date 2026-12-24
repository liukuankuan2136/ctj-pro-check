"""Portable format-2 examples exercised through the cloud and controlled HTTP runner."""
import copy
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from jsonschema import ValidationError

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "B/assets/v5"
sys.path[:0] = [str(ROOT / "B"), str(ROOT / "B/demo")]
from analysis import contracts, graph, v5
from analysis.compile_v5 import compile_bundle, compile_item, read
from verify import Cloud, HOOK
from verify_interface_impact import initialize, RULE


class Users(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.path = self.path
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"data": self.server.payload}).encode())


class FormatTwo(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.bundle = self.folder / "release"

    def compile(self, name, repo):
        compile_bundle([ASSETS / name], ASSETS / "配套资产示例.yml", repo, ["CR-08.java-empty-catch"], self.bundle)
        policy = self.bundle / "impact.json"
        return next(iter(contracts.load(graph.contract_bytes(json.loads(policy.read_bytes()), ROOT, policy)).values()))

    def test_cloud_webhook_v5(self):
        self.compile("凭证下载.yml", "evcsp-be")
        cloud = Cloud(self.folder, initializer=initialize, extra_environment={
            "PROCHECK_INTERFACE_DIR": str(self.bundle), "PROCHECK_GRAPH_POLICY": ""})
        self.addCleanup(cloud.stop)
        cloud.start()
        cloud.publish(cloud.snapshot(), [{"ruleId": RULE, "ruleVersion": "5", "enabled": True,
                                          "recipientRole": "DEVELOPER"}])
        queued = cloud.call("/integrations/gitlab/webhook", None, "POST", {
            "object_kind": "merge_request", "project": {"id": 1}, "object_attributes": {"iid": 1}},
            expected=202, headers={"X-Gitlab-Token": HOOK, "X-Gitlab-Event": "Merge Request Hook"})
        alerts = cloud.runtime(queued)["interfaceAlerts"]
        self.assertEqual(2, len(alerts))
        self.assertEqual({"5"}, {row["contractVersion"] for row in alerts})

    def test_generic_get_and_schema(self):
        item = self.compile("用户查询.yml", "example")
        server = HTTPServer(("127.0.0.1", 0), Users)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        Thread(target=server.serve_forever, daemon=True).start()
        origin = "http://127.0.0.1:%s" % server.server_port
        fixture = {"approved": True, "version": 1, "schemaOnly": True}
        server.payload = {"id": "U001", "enabled": False}
        def run():
            return contracts.execute(item, fixture, origin)[0]["status"]
        self.assertEqual("PASS", run())
        self.assertEqual("/users/U001", server.path)
        server.payload["enabled"] = 0
        self.assertEqual("BLOCK", run())
        server.payload = {"id": "wrong", "enabled": False}
        self.assertEqual("BLOCK", run())
        fixture["approved"] = False
        self.assertEqual("INCOMPLETE", run())

    def test_invalid_input(self):
        item, assets = read(ASSETS / "用户查询.yml"), read(ASSETS / "配套资产示例.yml")
        for mutation in ({"op": "unknown"}, {"op": "equalsRequest"}, {"op": "exists", "value": 0}):
            invalid = copy.deepcopy(item)
            invalid["assertions"][0]["checks"][0] = dict(mutation, path="/data/id")
            with self.assertRaises(ValidationError):
                compile_item(invalid, assets, "example")
        with self.assertRaises(ValueError):
            compile_item(item, assets, "other")
        invalid = self.folder / "bad.yml"
        invalid.write_text("version: 1\nversion: 2\n")
        with self.assertRaises(ValueError):
            read(invalid)

    def test_matrix_and_missing_coverage(self):
        item = self.compile("凭证下载.yml", "evcsp-be")
        fixture = {"approved": True, "version": 5, "success": {"/code": 0}}
        def reply(origin, endpoint, body):
            data = {"vouId": body["vouId"], "secretKey": {"key": "k", "version": 1},
                    "jsonData": "", "files": [{"fileName": "a", "fileType": "b",
                    "fileBase64": "c", "fileHash": "d", "isStandard": 0}]}
            return 200, json.dumps({"code": 0, "data": data}).encode()
        sample = item["runtime"]["fixtures"]["download-modes@1"]
        sample["matrix"]["/body/filter"] = [1]
        rows = v5.execute(item, fixture, "", reply)
        self.assertEqual(["files-only:/data/jsonData"], rows[-2]["failed"])
        self.assertEqual("MISSING_COVERAGE", rows[-1]["reason"])
        self.assertIn("both", rows[-1]["missing"])
        self.assertIn("body/filter", rows[-1]["missing"])

    def test_shared_project(self):
        assets = read(ASSETS / "配套资产示例.yml")
        assets["bindings"]["example.user.get@1"]["repositoryId"] = "evcsp-be"
        shared = self.folder / "shared.json"
        shared.write_text(json.dumps(assets), encoding="utf8")
        compile_bundle([ASSETS / "凭证下载.yml", ASSETS / "用户查询.yml"], shared, "evcsp-be",
                       ["required"], self.bundle)
        policy = self.bundle / "impact.json"
        configured = json.loads(policy.read_bytes())
        items = contracts.load(graph.contract_bytes(configured, ROOT, policy))
        self.assertEqual(set(items), set(configured["entries"]))
        self.assertEqual(2, len(items))

    def test_operators(self):
        for value in (False, 0, [], "", None):
            self.assertTrue(v5.check(dict(path="/id", op="exists"), {}, {"id": value}))
            self.assertFalse(v5.check(dict(path="/id", op="notEmpty"), {}, {"id": value}))
        self.assertFalse(v5.check(dict(path="/id", op="equals", value=0), {}, {"id": False}))
        self.assertTrue(v5.check(dict(path="/a~1b/0", op="equals", value=0), {}, {"a/b": [0]}))
        self.assertTrue(v5.check(dict(path="/id", op="absentOrNull"), {}, {}))
        self.assertFalse(v5.check(dict(path="/id", op="absentOrNull"), {}, {"id": []}))


if __name__ == "__main__":
    unittest.main()
