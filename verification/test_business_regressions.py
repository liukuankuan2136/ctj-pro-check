import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "B"))

from analysis import business_assets, scenario_runner


def response(code="0000", **extra):
    payload = {"code": code}
    payload.update(extra)
    return 200, json.dumps(payload, ensure_ascii=False).encode()


class Readback:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def query(self, name, params=()):
        self.calls.append((name, tuple(params)))
        if isinstance(self.rows, Exception):
            raise self.rows
        return self.rows


def base_flow():
    return {
        "id": "FLOW",
        "requiredSteps": ["upload", "delete"],
        "steps": [
            {
                "id": "upload", "role": "business",
                "path": "/api/external/batchUploadVoucher",
                "body": {"files": [{"fileName": "a.xml", "content": "${content}", "fileHash": "${hash}"}]},
                "capture": {"vouId": "$.data.successList[0].vouId"},
                "assert": [
                    {"id": "upload-status", "type": "httpStatus", "equals": 200},
                    {"id": "upload-code", "type": "jsonEquals", "path": "$.code", "equals": "0000"},
                    {"id": "upload-count", "type": "jsonEquals", "path": "$.data.successCount", "equals": 1},
                ],
            },
            {
                "id": "query", "role": "business",
                "path": "/api/external/getVouIdList",
                "body": {"vouType": 1800, "pageNo": "${pageNo}"},
                "assert": [
                    {"id": "query-code", "type": "jsonEquals", "path": "$.code", "equals": "0000"},
                    {"id": "query-contains", "type": "jsonContains", "path": "$..vouId", "value": "${vouId}"},
                ],
            },
            {
                "id": "delete", "role": "business",
                "path": "/api/external/deleteVoucher",
                "body": {"vouIds": ["${vouId}"]},
                "assert": [
                    {"id": "delete-code", "type": "jsonEquals", "path": "$.code", "equals": "6010"},
                    {"id": "delete-text", "type": "bodyContains", "value": "删除失败：凭证状态为已使用无法删除"},
                ],
                "readback": {
                    "query": "state", "params": ["${vouId}"], "minRows": 1,
                    "identity": {"mode": "id_set", "field": "vouId", "expected": ["${vouId}"]},
                    "assert": [
                        {"id": "rb-deleted", "type": "jsonEquals", "path": "$[0].isDeleted", "equals": 0},
                        {"id": "rb-entry", "type": "jsonEquals", "path": "$[0].entryStatus", "equals": 1},
                        {"id": "rb-nonempty", "type": "jsonNotEmpty", "path": "$[0].vouId"},
                    ],
                },
            },
        ],
    }


class ScenarioRegressionTests(unittest.TestCase):
    def run_flow(self, send=None, readback=None, scenario=None, context=None, requirements=None):
        default_ctx = {"content": "eA==", "hash": "abc", "pageNo": 1}
        runner = scenario_runner.ScenarioRunner(send=send, readback=readback)
        return runner.run(scenario or base_flow(), "http://127.0.0.1", context or default_ctx, requirements=requirements)

    def test_neg01_empty_scenario_incomplete(self):
        result = self.run_flow(scenario={"id": "EMPTY", "steps": []})
        self.assertEqual("INCOMPLETE", result["status"])
        self.assertEqual("EMPTY_SCENARIO", result["reason"])

    def test_neg02_missing_assertion_incomplete(self):
        scenario = {"id": "NO_ASSERT", "steps": [{"id": "s1", "path": "/test"}]}
        result = self.run_flow(scenario=scenario, send=lambda *a: (500, b"error"))
        self.assertEqual("INCOMPLETE", result["status"])
        self.assertIn("MISSING_ASSERTION", result["reason"])

    def test_neg03_http500_without_assertion_not_pass(self):
        scenario = {"id": "NO_ASSERT", "steps": [{"id": "s1", "path": "/test", "role": "business"}]}
        result = self.run_flow(scenario=scenario, send=lambda *a: (500, b"error"))
        self.assertNotEqual("PASS", result["status"])
        self.assertEqual("INCOMPLETE", result["status"])

    def test_neg04_and_05_context_substitution_in_assertions(self):
        def send(method, origin, path, body, headers):
            if path.endswith("batchUploadVoucher"):
                return response(data={"successCount": 1, "successList": [{"vouId": "V1"}]})
            if path.endswith("getVouIdList"):
                # assert receives rendered V1; another ID must fail
                target = json.loads(body)["vouType"]
                return response(data={"vouList": [{"vouId": "V1" if target == 1800 else "V2"}]})
            if path.endswith("deleteVoucher"):
                return 200, json.dumps({"code": "6010", "message": "删除失败：凭证状态为已使用无法删除"}, ensure_ascii=False).encode()
            return response()

        rows = [{"vouId": "V1", "isDeleted": 0, "entryStatus": 1}]
        ok = self.run_flow(send=send, readback=Readback(rows))
        self.assertEqual("PASS", ok["status"], ok)
        self.assertEqual(1, ok["context"]["pageNo"] if "pageNo" in ok["context"] else 1)
        # same flow but query returns a different voucher id -> BLOCK
        scenario = base_flow()
        scenario["steps"][1]["body"]["vouType"] = 9999
        bad = self.run_flow(send=send, readback=Readback(rows), scenario=scenario)
        self.assertEqual("BLOCK", bad["status"])
        self.assertTrue(any("jsonContains" in f for f in bad["steps"][-1]["failed"]))

    def test_neg06_missing_variable_in_assertion_incomplete(self):
        scenario = {"id": "MISS", "steps": [{
            "id": "s1", "path": "/test",
            "assert": [{"type": "jsonEquals", "path": "$.vouId", "equals": "${missingId}"}],
        }]}
        result = self.run_flow(scenario=scenario, send=lambda *a: response(vouId="V1"))
        self.assertEqual("INCOMPLETE", result["status"])
        self.assertIn("MISSING_VARIABLE", result["reason"])

    def test_neg07_failed_delete_but_data_deleted_blocks(self):
        def send(method, origin, path, body, headers):
            if path.endswith("batchUploadVoucher"):
                return response(data={"successCount": 1, "successList": [{"vouId": "V1"}]})
            if path.endswith("getVouIdList"):
                return response(data={"vouList": [{"vouId": "V1"}]})
            return 200, json.dumps({"code": "6010", "message": "删除失败：凭证状态为已使用无法删除"}, ensure_ascii=False).encode()
        rows = [{"vouId": "V1", "isDeleted": 1, "entryStatus": 1}]
        result = self.run_flow(send=send, readback=Readback(rows))
        self.assertEqual("BLOCK", result["status"])
        self.assertEqual("READBACK_ASSERTION_FAILED", result["reason"])

    def test_neg08_readback_unavailable_incomplete(self):
        def send(method, origin, path, body, headers):
            if path.endswith("batchUploadVoucher"):
                return response(data={"successCount": 1, "successList": [{"vouId": "V1"}]})
            if path.endswith("getVouIdList"):
                return response(data={"vouList": [{"vouId": "V1"}]})
            return 200, json.dumps({"code": "6010", "message": "删除失败：凭证状态为已使用无法删除"}, ensure_ascii=False).encode()
        result = self.run_flow(send=send, readback=None)
        self.assertEqual("INCOMPLETE", result["status"])
        self.assertIn("MISSING_READBACK", result["reason"])
        result2 = self.run_flow(send=send, readback=Readback(RuntimeError("db down")))
        self.assertEqual("INCOMPLETE", result2["status"])
        self.assertIn("READBACK_FAILED", result2["reason"])

    def test_neg09_removed_required_assertion_detected(self):
        def send(method, origin, path, body, headers):
            if path.endswith("batchUploadVoucher"):
                return response(data={"successCount": 1, "successList": [{"vouId": "V1"}]})
            if path.endswith("getVouIdList"):
                return response(data={"vouList": [{"vouId": "V1"}]})
            return 200, json.dumps({"code": "6010", "message": "删除失败：凭证状态为已使用无法删除"}, ensure_ascii=False).encode()

        scenario = base_flow()
        scenario["steps"][2]["assert"] = []
        scenario["steps"][2]["role"] = "business"  # no readback? readback still has assert -> need both gone
        scenario["steps"][2].pop("readback")
        result = self.run_flow(scenario=scenario, send=send, readback=Readback([]))
        self.assertEqual("INCOMPLETE", result["status"])
        self.assertIn("MISSING_ASSERTION", result["reason"])
        # Independent manifest catches deletion of a named assertion even if another remains
        scenario2 = base_flow()
        scenario2["steps"][0]["assert"] = [a for a in scenario2["steps"][0]["assert"] if a.get("id") != "upload-count"]
        req = {"upload": {"assert": ["upload-status", "upload-code", "upload-count"]}}
        result2 = self.run_flow(scenario=scenario2, send=send, requirements=req)
        self.assertEqual("INCOMPLETE", result2["status"])
        self.assertEqual("REQUIRED_ASSERTION_MISSING", result2["reason"])

    def test_neg11_partial_flow_not_pass(self):
        scenario = base_flow()
        scenario["steps"] = scenario["steps"][:1]
        result = self.run_flow(scenario=scenario, send=lambda *a: response(data={"successCount": 1, "successList": [{"vouId": "V1"}]}))
        self.assertEqual("INCOMPLETE", result["status"])
        self.assertEqual("MISSING_REQUIRED_STEP", result["reason"])

    def test_neg12_null_vs_exists_and_nonempty(self):
        raw = json.dumps({"a": None, "b": "", "c": [], "d": 0, "e": False}).encode()
        ok_exists = scenario_runner.check_assertion({"type": "jsonExists", "path": "$.a"}, 200, raw, json.loads(raw))
        self.assertTrue(ok_exists[0])  # jsonExists keeps original null-exists semantics
        not_empty = scenario_runner.check_assertion({"type": "jsonNotEmpty", "path": "$.a"}, 200, raw, json.loads(raw))
        self.assertFalse(not_empty[0])
        for path, expected in (("$.b", False), ("$.c", False), ("$.d", True), ("$.e", True)):
            self.assertEqual(expected, scenario_runner.check_assertion({"type": "jsonNotEmpty", "path": path}, 200, raw, json.loads(raw))[0])

    def test_neg13_success_text_with_failed_code_blocks(self):
        scenario = {"id": "CODE", "steps": [{
            "id": "s1", "path": "/test",
            "assert": [
                {"type": "bodyContains", "value": "成功"},
                {"type": "jsonEquals", "path": "$.code", "equals": "0000"},
            ],
        }]}
        result = self.run_flow(scenario=scenario, send=lambda *a: (200, json.dumps({"code": "9999", "message": "操作成功"}, ensure_ascii=False).encode()))
        self.assertEqual("BLOCK", result["status"])

    def test_neg14_success_code_but_wrong_db_state_blocks(self):
        def send(method, origin, path, body, headers):
            if path.endswith("batchUploadVoucher"):
                return response(data={"successCount": 1, "successList": [{"vouId": "V1"}]})
            if path.endswith("getVouIdList"):
                return response(data={"vouList": [{"vouId": "V1"}]})
            return 200, json.dumps({"code": "6010", "message": "删除失败：凭证状态为已使用无法删除"}, ensure_ascii=False).encode()
        rows = [{"vouId": "V1", "isDeleted": 0, "entryStatus": 2}]
        result = self.run_flow(send=send, readback=Readback(rows))
        self.assertEqual("BLOCK", result["status"])
        self.assertIn("rb-entry", "".join(result["steps"][-1]["failed"]))

    def test_neg15_other_voucher_id_as_current_blocks(self):
        # capture V1, but delete response asserts data.vouId equals captured id and returns V2
        scenario = {"id": "ID", "steps": [
            {"id": "upload", "path": "/upload", "capture": {"vouId": "$.data.successList[0].vouId"},
             "assert": [{"type": "jsonEquals", "path": "$.code", "equals": "0000"}]},
            {"id": "download", "path": "/download",
             "assert": [{"type": "jsonEquals", "path": "$.data.vouId", "equals": "${vouId}"}]},
        ]}
        def send(method, origin, path, body, headers):
            if path == "/upload":
                return response(data={"successList": [{"vouId": "V1"}]})
            return response(data={"vouId": "V2"})
        result = self.run_flow(scenario=scenario, send=send, context={})
        self.assertEqual("BLOCK", result["status"])

    def test_neg16_expected_business_rejection_and_unchanged_data_passes(self):
        def send(method, origin, path, body, headers):
            if path.endswith("batchUploadVoucher"):
                return response(data={"successCount": 1, "successList": [{"vouId": "V1"}]})
            if path.endswith("getVouIdList"):
                return response(data={"vouList": [{"vouId": "V1"}]})
            return 200, json.dumps({"code": "6010", "message": "删除失败：凭证状态为已使用无法删除"}, ensure_ascii=False).encode()
        result = self.run_flow(send=send, readback=Readback([{"vouId": "V1", "isDeleted": 0, "entryStatus": 1}]))
        self.assertEqual("PASS", result["status"], result)

    def test_neg17_empty_readback_when_record_required_blocks(self):
        def send(method, origin, path, body, headers):
            if path.endswith("batchUploadVoucher"):
                return response(data={"successCount": 1, "successList": [{"vouId": "V1"}]})
            if path.endswith("getVouIdList"):
                return response(data={"vouList": [{"vouId": "V1"}]})
            return 200, json.dumps({"code": "6010", "message": "删除失败：凭证状态为已使用无法删除"}, ensure_ascii=False).encode()
        result = self.run_flow(send=send, readback=Readback([]))
        self.assertEqual("BLOCK", result["status"])
        self.assertIn("READBACK_IDENTITY", "".join(result["steps"][-1]["failed"]))

    def test_neg18_invalid_assertion_config_incomplete(self):
        for assertion in (
            {"type": "jsonEquals", "path": "$.a"},
            {"type": "jsonContains", "path": "$.a"},
            {"type": "httpStatus"},
            {"type": "jsonUnknown", "path": "$.a"},
        ):
            scenario = {"id": "BAD", "steps": [{"id": "s1", "path": "/t", "assert": [assertion]}]}
            result = self.run_flow(scenario=scenario, send=lambda *a: response(a=1))
            self.assertEqual("INCOMPLETE", result["status"], assertion)

    def test_neg19_missing_required_scenario_in_suite_incomplete(self):
        send = lambda *a: (500, b"error")
        result = scenario_runner.run_suite([], {"SF0003-flow-draft": {}}, "http://127.0.0.1", send=send)
        self.assertEqual("INCOMPLETE", result["status"])
        self.assertTrue(any("MISSING_REQUIRED_SCENARIO" in gap for gap in result["gaps"]))

    def test_fix04_type_preserving_render_and_nested_assertion_vars(self):
        self.assertEqual(5, scenario_runner.render("${n}", {"n": 5}))
        self.assertIs(True, scenario_runner.render("${flag}", {"flag": True}))
        self.assertEqual([1, 2], scenario_runner.render("${items}", {"items": [1, 2]}))
        self.assertEqual({"a": 1}, scenario_runner.render("${obj}", {"obj": {"a": 1}}))
        rendered = scenario_runner.render({"type": "jsonContains", "path": "$..vouId", "value": "${vouId}"}, {"vouId": "V1"})
        self.assertEqual("V1", rendered["value"])

    def test_neg03b_explicit_http_error_expectation_allowed(self):
        scenario = {"id": "EXPECTED_500", "steps": [{
            "id": "s1", "path": "/t", "assert": [
                {"type": "httpStatus", "equals": 500},
                {"type": "jsonEquals", "path": "$.code", "equals": "SYS_ERROR"},
            ],
        }]}
        result = self.run_flow(scenario=scenario, send=lambda *a: (500, b'{"code":"SYS_ERROR"}'))
        self.assertEqual("PASS", result["status"])


class AssetQualityRegressionTests(unittest.TestCase):
    def test_neg10_mojibake_detected(self):
        assets = business_assets.load_assets()
        broken = copy.deepcopy(assets)
        bad = "任务口径".encode("utf-8").decode("latin-1")
        broken["rules"]["rules"][0]["basis"] = bad
        errors, _ = business_assets.validate_assets(broken)
        self.assertTrue(any("MOJIBAKE" in e for e in errors), errors)

    def test_control_char_empty_field_and_orphan_review_detected(self):
        assets = business_assets.load_assets()
        broken = copy.deepcopy(assets)
        broken["rules"]["rules"][0]["name"] = ""
        broken["rules"]["rules"][1]["basis"] = "bad\u0001text"
        broken["review"]["records"][0]["rule"] = "NO-SUCH-RULE"
        errors, _ = business_assets.validate_assets(broken)
        joined = "\n".join(errors)
        self.assertIn("EMPTY_FIELD", joined)
        self.assertIn("CONTROL_CHAR", joined)
        self.assertIn("ORPHAN_REVIEW", joined)

    def test_confirmation_without_review_or_mismatch_detected(self):
        assets = business_assets.load_assets()
        broken = copy.deepcopy(assets)
        rule = next(r for r in broken["rules"]["rules"] if r["id"] == "AUTH-001")
        rule["confirmation"] = "CANDIDATE"
        errors, _ = business_assets.validate_assets(broken)
        self.assertTrue(any("CANDIDATE_HAS_REVIEW" in e for e in errors))
        rule2 = next(r for r in broken["rules"]["rules"] if r["id"] == "AUTH-002")
        rule2["confirmation"] = "CONFIRMED"
        errors2, _ = business_assets.validate_assets(broken)
        self.assertTrue(any("CONFIRMATION_WITHOUT_REVIEW" in e for e in errors2))

    def test_neg20_mirror_mismatch_detected(self):
        assets = business_assets.load_assets()
        mirror = copy.deepcopy(assets)
        mirror["gates"]["gates"][0]["goal"] = "changed only in asset"
        errors, _ = business_assets.validate_assets(assets, mirror)
        self.assertTrue(any("MIRROR_MISMATCH" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main()
