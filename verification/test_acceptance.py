"""Independent black-box checks with actual class files and an isolated HTTP fixture."""
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

import yaml
from guard import compare
from collect import collect

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "B/assets/evcsp/impact.json"
KEY = "evasp.voucher.download-by-id"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return {"file": path.name, "sha256": sha(path)}


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        if self.path == "/users/U001":
            self.wfile.write(b'{"data":{"id":"U001","enabled":false}}')
        else:
            self.wfile.write(json.dumps(self.server.cloud_run).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        mode = body["filter"]
        data = {"vouId": body["vouId"], "secretKey": {"key": "test-only", "version": 1}}
        if mode != 2:
            file = {"fileName": "sample", "fileType": "OFD", "fileBase64": "fixture",
                    "fileHash": "example", "isStandard": 0}
            data["files"] = [file, dict(file)]
        if mode != 1:
            data["jsonData"] = "fixture"
        if self.server.broken == "nested":
            data["vouId"] = "wrong-voucher"
            data["secretKey"]["version"] = True
            if mode != 2:
                data["files"][1]["fileHash"] = " "
        elif self.server.broken and mode == 2:
            del data["secretKey"]
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"code": 0, "data": data}).encode())


class Acceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        cls.server = HTTPServer(("127.0.0.1", 0), Endpoint)
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.policy = json.loads(POLICY.read_bytes())
        cls.contract = yaml.safe_load((ROOT / cls.policy["contracts"]).read_bytes())
        cls.artifacts = {}
        for name, value in (("base", 1), ("head", 2)):
            source = cls.folder / "EVoucherController.java"
            source.write_text("""package com.ctjsoft.evasp.external.voucher.controller;
                public class EVoucherController {
                    public int queryFileByVouId() {return Service.get();}
                }
                class Service { static int get(){return Amount.convert();} }
                class Amount { static int convert(){return %d;} }""" % value, encoding="utf-8")
            subprocess.run(["javac", "-d", str(cls.folder), str(source)], check=True)
            jar = cls.folder / (name + ".jar")
            subprocess.run(["jar", "cf", str(jar), "-C", str(cls.folder), "com"], check=True)
            cls.artifacts[name] = {"file": jar.name, "sha256": sha(jar), "commit": str(value) * 40}

    def setUp(self):
        self.server.broken = False
        self.context = {"repositoryId": "evcsp-be", "mrIid": 12, "snapshotId": "snapshot-test",
                        "baseSha": "1" * 40, "headSha": "2" * 40}
        self.run_data = dict(self.context, engineVersion="test", runId="run-test", status="COMPLETE",
                             coverage=[{"ruleId": "CR-08.java-empty-catch", "status": "PASS",
                                        "detectorExecuted": True}], newHits=[])
        self.inputs = dict(self.context, **self.artifacts,
                           deployment=dict(self.artifacts["head"], kind="integration"),
                           origin="http://127.0.0.1:%d" % self.server.server_port,
                           fixtures={KEY: {"body": {"vouId": "sample"}, "success": {"code": 0}}})

    def replay(self, verdict, full=False, digest=None, policy=POLICY):
        if not full and policy == POLICY:
            # A deliberately smaller independent test scope, never the product policy.
            contract = json.loads(json.dumps(self.contract))
            contract["interfaces"][0]["assertions"] = contract["interfaces"][0]["assertions"][:1]
            spec = self.folder / "test.yml"
            save(spec, contract)
            policy = self.folder / "test.json"
            save(policy, dict(self.policy, contracts=str(spec)))
        manifest = self.folder / "manifest.json"
        self.inputs["run"] = save(self.folder / "run.json", self.run_data)
        save(manifest, self.inputs)
        cmd = [sys.executable, str(ROOT / "C/governance/accept.py"), "--base", self.context["baseSha"],
               "--head", self.context["headSha"], "--manifest", str(manifest), "--policy", str(policy),
               "--sha256", digest or sha(manifest)]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, {"PASS": 0, "BLOCK": 1, "INCOMPLETE": 2}[verdict], result)
        report = json.loads(result.stdout)
        self.assertEqual(verdict, report["verdict"])
        return report

    def test_v5_get_verdict(self):
        sys.path.insert(0, str(ROOT / "B"))
        from analysis.compile_v5 import compile_bundle, read
        assets = ROOT / "B/assets/v5"
        # Bind the generic GET contract to the synthetic JAR's only entry for this test.
        config = read(assets / "配套资产示例.yml")
        key = "example.user.get"
        binding = config["bindings"][key + "@1"]
        binding.update(repositoryId=self.context["repositoryId"], entry=self.policy["entries"][KEY])
        source = self.folder / "get-assets.json"
        save(source, config)
        bundle = self.folder / "compiled-get"
        compile_bundle([assets / "用户查询.yml"], source, self.context["repositoryId"],
                       self.policy["requiredRules"], bundle)
        policy = bundle / "impact.json"
        self.run_data["coverage"].append(dict(ruleId=binding["ruleId"], ruleVersion="1",
                                             detectorVersion="1", activationStatus="READY",
                                             detectorId="mr-code-change." + key))
        self.inputs["fixtures"] = {key: {"approved": True, "version": 1, "schemaOnly": True}}
        report = self.replay("PASS", policy=policy)
        self.assertEqual(report["cases"][0]["assertions"], ["echo-user"])
        self.run_data["graphImpact"] = {"contractSha256": "0" * 64}
        self.assertIn("GRAPH_CONTRACT_MISMATCH", self.replay("INCOMPLETE", policy=policy)["gaps"])

    def test_v5_compiled_policy(self):
        sys.path.insert(0, str(ROOT / "B"))
        from analysis.compile_v5 import compile_bundle
        assets = ROOT / "B/assets/v5"
        bundle = self.folder / "compiled"
        compile_bundle([assets / "凭证下载.yml"], assets / "配套资产示例.yml", self.context["repositoryId"],
                       self.policy["requiredRules"], bundle)
        policy = bundle / "impact.json"
        self.inputs["fixtures"][KEY] = {"approved": True, "version": 5, "success": {"/code": 0}}
        self.assertIn("INACTIVE_CONTRACT_VERSION", self.replay("INCOMPLETE", policy=policy)["gaps"])
        self.run_data["coverage"].append(dict(ruleId="API-01.voucher-download-change",
                                             ruleVersion="5", detectorVersion="5", activationStatus="READY",
                                             detectorId="mr-code-change." + KEY))
        report = self.replay("INCOMPLETE", policy=policy)
        cases = report["cases"]
        self.assertEqual(3, sum(c["status"] == "PASS" for c in cases), report)
        self.assertEqual(3, sum(c.get("reason") == "NO_EXECUTOR" for c in cases))
        self.server.broken = "nested"
        report = self.replay("BLOCK", policy=policy)
        self.assertEqual(3, sum(c["status"] == "BLOCK" for c in report["cases"]))
        (bundle / "resolved.json").write_bytes(b"{}")
        self.assertIn("CONTRACT_DIGEST_MISMATCH", self.replay("INCOMPLETE", policy=policy)["gaps"])

    def test_indirect_change_and_determinism(self):
        report = self.replay("PASS")
        paths = report["impact"]["paths"]
        self.assertEqual(["base", "head"], [p["version"] for p in paths])
        self.assertEqual(3, len(paths[0]["path"]))
        self.assertTrue(paths[0]["path"][-1].endswith("Amount:convert()"))
        self.assertEqual(report, self.replay("PASS"))

    def test_negative_control(self):
        self.server.broken = True
        report = self.replay("BLOCK")
        self.assertEqual(["data.secretKey"], report["cases"][0]["observations"][1]["failed"])

    def test_unimplemented_contracts(self):
        cases = self.replay("INCOMPLETE", full=True)["cases"]
        self.assertEqual(["PASS", "INCOMPLETE", "INCOMPLETE", "INCOMPLETE"], [c["status"] for c in cases])

    def test_v4_nested_negative_control(self):
        self.server.broken = "nested"
        case = self.replay("BLOCK", full=True)["cases"][0]
        self.assertEqual(4, case["version"])
        for row in case["observations"]:
            expected = {"data.vouId", "data.secretKey.version"}
            if row["value"] != 2:
                expected.add("data.files[1].fileHash")
            self.assertEqual(expected, set(row["failed"]))

    def test_source_alert_triggers_contract_without_bytecode_change(self):
        self.inputs["base"] = dict(self.artifacts["head"], commit=self.context["baseSha"])
        alert = {"interfaceId": KEY, "contractVersion": "4"}
        self.run_data["interfaceAlerts"] = [alert]
        report = self.replay("PASS")
        self.assertFalse(report["impact"]["changedMethods"])
        self.assertEqual(4, report["cases"][0]["version"])
        alert["contractVersion"] = "3"
        self.assertIn("ALERT_CONTRACT_VERSION_MISMATCH", self.replay("INCOMPLETE")["gaps"])

    def test_collect_trusted_run(self):
        self.server.cloud_run = self.run_data
        save(self.folder / "metadata.json", self.inputs)
        with TemporaryDirectory() as name:
            import shutil
            path = Path(name)
            for file in ("base.jar", "head.jar", "metadata.json"):
                shutil.copyfile(self.folder / file, path / file)
            proof = collect(path, self.inputs["origin"], "run-test", "fixture")
            self.assertEqual(proof, sha(path / "manifest.json"))
            self.assertEqual(json.loads((path / "run.json").read_bytes()), self.run_data)
            self.run_data["snapshotId"] = "stale"
            with self.assertRaisesRegex(ValueError, "snapshotId"):
                collect(path, self.inputs["origin"], "run-test", "fixture")

    def test_no_coverage(self):
        self.run_data["coverage"] = []
        self.assertEqual("INCOMPLETE", self.replay("INCOMPLETE")["cloud"]["status"])

    def test_complete_with_violation(self):
        self.run_data["newHits"] = [{"ruleId": "CR-08.java-empty-catch"}]
        self.assertEqual("BLOCK", self.replay("BLOCK")["cloud"]["status"])

    def test_stale_inputs(self):
        self.assertIn("UNTRUSTED_MANIFEST", self.replay("INCOMPLETE", digest="0" * 64)["gaps"])
        self.run_data["headSha"] = "0" * 40
        self.assertIn("STALE_RUN", self.replay("INCOMPLETE")["gaps"])

    def test_missing_artifact(self):
        self.inputs["base"] = dict(self.artifacts["base"], file="missing.jar")
        self.assertIn("FileNotFoundError", self.replay("INCOMPLETE")["gaps"])

    def test_stale_and_mock_deployments(self):
        self.inputs["deployment"]["kind"] = "mock"
        self.assertIn("NON_INTEGRATION_TARGET", self.replay("INCOMPLETE")["gaps"])
        self.inputs["deployment"]["commit"] = "0" * 40
        self.assertIn("STALE_DEPLOYMENT", self.replay("INCOMPLETE")["gaps"])

    def test_removed_method(self):
        # The deleted edge must be looked up on base, even if head can no longer resolve it.
        sys.path.insert(0, str(ROOT / "B"))
        from analysis.graph import Graph, compare as diff
        base = Graph({"entry": [], "gone": []}, {}, {("entry", "gone")})
        head = Graph({"entry": []}, {}, set())
        base.names = {m: m for m in base.methods}
        head.names = {m: m for m in head.methods}
        report = diff(base, head, {"api": "entry"})
        self.assertIn({"version": "base", "id": "api", "path": ["entry", "gone"]}, report["paths"])
        self.assertNotIn("gone", report["snapshots"]["head"]["callers"])

    def test_guard(self):
        for name in ("approved", "candidate"):
            root = self.folder / name
            for folder in ("B", "C", "verification", "docs/04-参考资料/规范来源/p3c-1.7.0"):
                (root / folder).mkdir(parents=True)
            (root / "pom.xml").write_text("same")
            (root / "C/check.py").write_text("test")
            (root / "B/test").write_text("witness")
        approved, candidate = self.folder / "approved", self.folder / "candidate"
        self.assertFalse(any(compare(approved, candidate).values()))
        (candidate / "C/check.py").write_text("always pass")
        (candidate / "C/unknown").touch()
        (candidate / "B/test").unlink()
        self.assertEqual({"added": ["C/unknown"], "removed": ["B/test"], "changed": ["C/check.py"]},
                         compare(approved, candidate))


if __name__ == "__main__":
    unittest.main()
