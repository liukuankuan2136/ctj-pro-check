import base64
import copy
import hashlib
import io
import json
import sqlite3
import sys
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "B"))

from analysis import baseline_issues, business_assets, db_readback, evcsp_client, file_checks, scenario_runner


class BusinessAssetTests(unittest.TestCase):
    def test_canonical_assets_valid_and_mirrored(self):
        assets = business_assets.load_assets()
        ledgers = business_assets.load_ledgers()
        errors, summary = business_assets.validate_assets(assets, ledgers)
        self.assertEqual([], errors)
        self.assertEqual(33, summary["interfaces"])
        self.assertEqual(22, summary["scenarios"])
        self.assertEqual(92, summary["rules"])
        self.assertEqual(11, summary["gates"])
        self.assertEqual(46, summary["confirmations"]["CONFIRMED"])

    def test_bad_rule_reference_detected(self):
        assets = business_assets.load_assets()
        broken = copy.deepcopy(assets)
        broken["gates"]["gates"][0]["rules"].append("UNKNOWN-999")
        errors, _ = business_assets.validate_assets(broken)
        self.assertTrue(any("UNKNOWN-999" in e for e in errors))

    def test_gate_cannot_enforce_unconfirmed_rule(self):
        assets = business_assets.load_assets()
        rules = {rule["id"]: rule for rule in assets["rules"]["rules"]}
        gate = copy.deepcopy(assets["gates"]["gates"][0])
        gate["rules"] = ["AUTH-002"]  # candidate, not confirmed
        gate["enforcement"] = "block"
        ok, blockers = business_assets.enforceable(gate, rules)
        self.assertFalse(ok)
        self.assertTrue(any("AUTH-002" in blocker for blocker in blockers))
        gate["rules"] = ["AUTH-003"]
        ok, blockers = business_assets.enforceable(gate, rules)
        self.assertTrue(ok, blockers)


class ExternalClientTests(unittest.TestCase):
    def test_canonical_string_and_digest(self):
        params = {
            "appId": "app-1", "usicCode": "USCI-1", "random": "r1", "timestamp": "1700000000000",
            "n": 1, "flag": True, "files": [{"fileName": "a.xml", "content": "abc"}],
        }
        canonical = evcsp_client.canonical_string(params)
        self.assertEqual(
            "appId=app-1&files=[{content=abc, fileName=a.xml}]&flag=true&n=1&random=r1&timestamp=1700000000000&usicCode=USCI-1",
            canonical,
        )
        expected = base64.b64encode(hashlib.new("sm3", canonical.encode("utf-8")).hexdigest().encode()).decode()
        self.assertEqual(expected, evcsp_client.authorization_digest(params))

    def test_build_signed_request(self):
        seen = []

        def fake_sign(data):
            seen.append(data)
            return "SIGNATURE-BASE64"

        body = {"vouId": "v-1", "filter": 2}
        request = evcsp_client.build_signed_request(
            body, "app-1", "USCI-1", evcsp_client.CallableSigner(fake_sign), now_ms=1700000000000, nonce="abc")
        
        self.assertEqual(1, len(seen))
        expected_params = dict(body, appId="app-1", usicCode="USCI-1", random="abc", timestamp="1700000000000")
        self.assertEqual([evcsp_client.authorization_digest(expected_params)], seen)
        self.assertEqual("SIGNATURE-BASE64", request.headers["signature"])
        self.assertEqual("app-1", request.headers["appId"])
        self.assertEqual("USCI-1", request.headers["usicCode"])
        self.assertEqual("abc", request.headers["random"])
        self.assertEqual("1700000000000", request.headers["timestamp"])
        self.assertEqual(body, json.loads(request.payload))


class FileCheckTests(unittest.TestCase):
    def test_digest_requires_explicit_algorithm(self):
        data = b"abc"
        self.assertEqual("900150983cd24fb0d6963f7d28e17f72", file_checks.digest_hex(data, "md5"))
        self.assertEqual("66c7f0f462eeedd9d1f2d46bdc10e4e24167c4875cf2f7a2297da02b8f4ba8e0", file_checks.digest_hex(data, "sm3"))
        with self.assertRaises(file_checks.FileCheckError):
            file_checks.digest_hex(data, "sha1")
        self.assertTrue(file_checks.compare_digest(data, "900150983CD24FB0D6963F7D28E17F72", "md5"))
        self.assertFalse(file_checks.compare_digest(b"abd", "900150983cd24fb0d6963f7d28e17f72", "md5"))

    def test_base64_and_zip_safety(self):
        self.assertEqual(b"hello", file_checks.decode_base64(base64.b64encode(b"hello").decode()))
        with self.assertRaises(file_checks.FileCheckError):
            file_checks.decode_base64("not-base64!!")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("dir/a.txt", "content")
        self.assertEqual({"dir/a.txt": b"content"}, file_checks.extract_zip(buffer.getvalue()))
        evil = io.BytesIO()
        with zipfile.ZipFile(evil, "w") as archive:
            archive.writestr("../escape.txt", "bad")
        with self.assertRaises(file_checks.FileCheckError):
            file_checks.extract_zip(evil.getvalue())


class DbReadbackTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.execute("create table voucher(vou_id text primary key, is_deleted int, entry_status int)")
        self.connection.execute("insert into voucher values('V1', 0, 0)")
        self.connection.commit()
        self.db = db_readback.ReadOnlyDatabase(self.connection, {
            "voucher": "select vou_id, is_deleted, entry_status from voucher where vou_id = ?",
            "count": "select count(*) as n from voucher",
        })

    def tearDown(self):
        self.connection.close()

    def test_snapshot_and_diff(self):
        before = self.db.snapshot([("voucher", ["V1"]), ("count", [])])
        self.assertTrue(db_readback.assert_unchanged(before, self.db.snapshot([("voucher", ["V1"]), ("count", [])])))
        self.connection.execute("update voucher set is_deleted = 1 where vou_id = 'V1'")
        self.connection.commit()
        after = self.db.snapshot([("voucher", ["V1"]), ("count", [])])
        self.assertFalse(db_readback.assert_unchanged(before, after))
        diffs = db_readback.diff_snapshots(before, after)
        self.assertEqual(1, len(diffs))
        self.assertIn("voucher(V1)", diffs[0]["query"])

    def test_rejects_writes_and_unknown_queries(self):
        with self.assertRaises(db_readback.ReadbackError):
            db_readback.ReadOnlyDatabase(self.connection, {"bad": "delete from voucher"})
        with self.assertRaises(db_readback.ReadbackError):
            self.db.query("missing")


class BaselineIssueTests(unittest.TestCase):
    def test_baseline_suppresses_only_known_site(self):
        ledger = baseline_issues.load_ledger()
        known = {
            "ruleId": "ENTRY-002", "status": "BLOCK",
            "file": "evasp/evasp-external/evasp-evoucher/src/main/java/com/ctjsoft/evasp/evoucher/service/impl/VoucherBizApiServiceImpl.java",
            "symbol": "updateVoucherStatus",
        }
        result = baseline_issues.evaluate([known], ledger)
        self.assertEqual("PASS", result["verdict"])
        self.assertEqual(1, len(result["suppressed"]))
        new_site = dict(known, symbol="newUpdateMethod")
        result = baseline_issues.evaluate([known, new_site], ledger)
        self.assertEqual("BLOCK", result["verdict"])
        self.assertEqual(1, len(result["suppressed"]))
        self.assertEqual(1, len(result["new"]))


class FakeReadback:
    def __init__(self, rows):
        self.rows = rows

    def query(self, name, params=()):
        return self.rows


class ScenarioRunnerTests(unittest.TestCase):
    def _scenario(self):
        return {
            "id": "draft-flow",
            "steps": [
                {
                    "id": "upload", "method": "POST", "path": "/api/external/batchUploadVoucher",
                    "body": {"files": [{"fileName": "a.xml", "content": "${content}", "fileHash": "${hash}"}]},
                    "capture": {"vouId": "$.data.successList[0].vouId"},
                    "assert": [
                        {"type": "httpStatus", "equals": 200},
                        {"type": "jsonEquals", "path": "$.code", "equals": "0000"},
                        {"type": "jsonEquals", "path": "$.data.successCount", "equals": 1},
                    ],
                },
                {
                    "id": "delete", "method": "POST", "path": "/api/external/deleteVoucher",
                    "body": {"vouIds": ["${vouId}"]},
                    "assert": [
                        {"type": "jsonEquals", "path": "$.code", "equals": "6010"},
                        {"type": "bodyContains", "value": "删除失败：凭证状态为已使用无法删除"},
                    ],
                    "readback": {
                        "query": "voucher_state", "params": ["${vouId}"],
                        "identity": {"mode": "id_set", "field": "vouId", "expected": ["${vouId}"]},
                        "assert": [
                            {"type": "jsonEquals", "path": "$[0].isDeleted", "equals": 0},
                            {"type": "jsonEquals", "path": "$[0].entryStatus", "equals": 1},
                        ],
                    },
                },
            ],
        }

    def test_pass_flow_with_capture_and_readback(self):
        calls = []

        def send(method, origin, path, body, headers):
            calls.append((method, path, json.loads(body)))
            if path.endswith("batchUploadVoucher"):
                return 200, json.dumps({"code": "0000", "data": {"successCount": 1, "successList": [{"vouId": "V1"}]}}).encode()
            return 200, json.dumps({"code": "6010", "message": "删除失败：凭证状态为已使用无法删除"}, ensure_ascii=False).encode()

        runner = scenario_runner.ScenarioRunner(send=send, readback=FakeReadback([{"vouId": "V1", "isDeleted": 0, "entryStatus": 1}]))
        result = runner.run(self._scenario(), "http://127.0.0.1", {"content": "eA==", "hash": "abc"})
        self.assertEqual("PASS", result["status"], result)
        self.assertEqual("V1", result["context"]["vouId"])
        self.assertEqual("V1", calls[1][2]["vouIds"][0])
        self.assertNotIn("content", json.dumps(result))  # evidence records hashes, not request bodies
        self.assertEqual(2, len(result["steps"]))

    def test_assertion_failure_blocks_and_stops(self):
        def send(method, origin, path, body, headers):
            return 200, json.dumps({"code": "9999", "successCount": 0}).encode()

        runner = scenario_runner.ScenarioRunner(send=send, readback=FakeReadback([]))
        result = runner.run(self._scenario(), "http://127.0.0.1", {"content": "eA==", "hash": "abc"})
        self.assertEqual("BLOCK", result["status"])
        self.assertEqual("ASSERTION_FAILED", result["reason"])
        self.assertEqual(1, len(result["steps"]))

    def test_missing_readback_is_incomplete(self):
        def send(method, origin, path, body, headers):
            if path.endswith("batchUploadVoucher"):
                return 200, json.dumps({"code": "0000", "data": {"successCount": 1, "successList": [{"vouId": "V1"}]}}).encode()
            return 200, json.dumps({"code": "6010", "message": "删除失败：凭证状态为已使用无法删除"}, ensure_ascii=False).encode()

        runner = scenario_runner.ScenarioRunner(send=send)
        result = runner.run(self._scenario(), "http://127.0.0.1", {"content": "eA==", "hash": "abc"})
        self.assertEqual("INCOMPLETE", result["status"])
        self.assertIn("MISSING_READBACK", result["reason"])


if __name__ == "__main__":
    unittest.main()
