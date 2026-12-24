"""R2-NEG-01..22 long-lived regression tests (second-round independent acceptance)."""
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "B"))

from analysis import business_assets, g03_gate, scenario_runner


class SequenceReadback:
    def __init__(self, batches):
        self.batches = list(batches)
        self.calls = 0

    def query(self, name, params=()):
        batch = self.batches[min(self.calls, len(self.batches) - 1)]
        self.calls += 1
        return batch


def http_scenario(assertions, expected_http=None):
    step = {"id": "op", "role": "business", "method": "POST", "path": "/x", "assert": assertions}
    if expected_http is not None:
        step["expectedHttpStatus"] = expected_http
    return {"id": "HTTP", "steps": [step]}


def run_http(status, payload, assertions, expected_http=None):
    raw = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode()
    runner = scenario_runner.ScenarioRunner(send=lambda *a: (status, raw))
    return runner.run(http_scenario(assertions, expected_http), "http://127.0.0.1", {})


def readback_scenario(identity, expected=None, by_id=None):
    rb = {
        "query": "voucherStates", "params": expected or ["V1"], "minRows": len(expected or ["V1"]),
        "identity": identity,
        "assert": [{"id": "deleted", "type": "jsonEquals", "path": "$[0].isDeleted", "equals": 0}],
    }
    if by_id:
        rb["byId"] = by_id
        rb["assert"] = []
    return {"id": "RB", "steps": [{"id": "rb", "role": "readback", "readback": rb}]}


def run_readback(rows, scenario):
    runner = scenario_runner.ScenarioRunner(readback=SequenceReadback(rows if rows and isinstance(rows[0], list) else [rows]))
    return runner.run(scenario, "http://127.0.0.1", {})


def run_case(case_id, mock=None):
    config, requirements = g03_gate.load_definition()
    case = next(c for c in config["cases"] if c["id"] == case_id)
    mock = mock or g03_gate.MockEvcsp()
    if case.get("mockSetup"):
        mock.case_setups.setdefault(case_id, dict(case["mockSetup"]))
    runner = scenario_runner.ScenarioRunner(send=mock.send, readback=mock.readback)
    result = runner.run(g03_gate.build_scenario(case), "http://simulated.local",
                        dict(g03_gate.DEFAULT_CONTEXT), requirements=requirements[case_id])
    return result, mock


def step(result, step_id):
    return next(s for s in result["steps"] if s["id"] == step_id)


class R2NegHttpAndReadbackTests(unittest.TestCase):
    def test_r2_neg_01_http500_with_correct_code_blocks(self):
        result = run_http(500, {"code": "0000"}, [{"type": "jsonEquals", "path": "$.code", "equals": "0000"}])
        self.assertEqual("BLOCK", result["status"])
        self.assertEqual("HTTP_STATUS_MISMATCH", result["reason"])

    def test_r2_neg_02_http500_with_success_text_blocks(self):
        assertions = [
            {"type": "jsonEquals", "path": "$.code", "equals": "0000"},
            {"type": "bodyContains", "value": "删除成功"},
        ]
        result = run_http(500, {"code": "0000", "message": "删除成功"}, assertions)
        self.assertEqual("BLOCK", result["status"])
        self.assertEqual("HTTP_STATUS_MISMATCH", result["reason"])

    def test_r2_neg_03_explicit_http_exception_with_business_expectation_passes(self):
        assertions = [
            {"type": "httpStatus", "equals": 403},
            {"type": "jsonEquals", "path": "$.code", "equals": "FORBIDDEN"},
        ]
        result = run_http(403, {"code": "FORBIDDEN"}, assertions, expected_http=403)
        self.assertEqual("PASS", result["status"], result)

    def test_r2_neg_04_readback_other_id_with_correct_state_blocks(self):
        scenario = readback_scenario({"mode": "id_set", "field": "vouId", "expected": ["V001"]}, ["V001"])
        result = run_readback([{"vouId": "V002", "isDeleted": 0}], scenario)
        self.assertEqual("BLOCK", result["status"])
        self.assertEqual("READBACK_IDENTITY_MISMATCH", result["reason"])

    def test_r2_neg_05_readback_missing_required_id_not_pass(self):
        scenario = readback_scenario({"mode": "id_set", "field": "vouId", "expected": ["V001"]}, ["V001"])
        result = run_readback([{"isDeleted": 0}], scenario)
        self.assertEqual("INCOMPLETE", result["status"])
        self.assertEqual("READBACK_IDENTITY_FIELD_MISSING", result["reason"])

    def test_r2_neg_06_before_after_readback_id_changed_blocks(self):
        rb = {"query": "voucherState", "params": ["V001"],
              "identity": {"mode": "id_set", "field": "vouId", "expected": ["V001"]},
              "assert": [{"id": "deleted", "type": "jsonEquals", "path": "$[0].isDeleted", "equals": 0}]}
        scenario = {"id": "BEFORE_AFTER", "steps": [
            {"id": "before", "role": "readback", "readback": rb},
            {"id": "after", "role": "readback", "readback": copy.deepcopy(rb)},
        ]}
        rows = [[{"vouId": "V001", "isDeleted": 0}], [{"vouId": "V002", "isDeleted": 0}]]
        result = run_readback(rows, scenario)
        self.assertEqual("BLOCK", result["status"])
        self.assertEqual("READBACK_IDENTITY_MISMATCH", result["reason"])
        self.assertEqual("after", result["steps"][-1]["id"])

    def test_r2_neg_07_batch_missing_id_not_pass(self):
        scenario = readback_scenario({"mode": "id_set", "field": "vouId", "expected": ["V1", "V2"]}, ["V1", "V2"])
        result = run_readback([{"vouId": "V1", "isDeleted": 0}], scenario)
        self.assertEqual("BLOCK", result["status"])
        self.assertEqual(["V2"], result["steps"][0]["readbackIdentity"]["missing"])

    def test_r2_neg_08_batch_duplicate_id_blocks(self):
        scenario = readback_scenario({"mode": "id_set", "field": "vouId", "expected": ["V1", "V2"]}, ["V1", "V2"])
        rows = [{"vouId": "V1", "isDeleted": 0}, {"vouId": "V2", "isDeleted": 0}, {"vouId": "V2", "isDeleted": 0}]
        result = run_readback(rows, scenario)
        self.assertEqual("BLOCK", result["status"])
        self.assertEqual("READBACK_IDENTITY_DUPLICATE", result["reason"])
        self.assertEqual(["V2"], result["steps"][0]["readbackIdentity"]["duplicates"])

    def test_r2_neg_09_batch_order_change_with_correct_ids_and_state_passes(self):
        scenario = readback_scenario(
            {"mode": "id_set", "field": "vouId", "expected": ["V1", "V2"]}, ["V1", "V2"],
            by_id=[{"key": "V1", "assert": [{"id": "entry", "type": "jsonEquals", "path": "$.entryStatus", "equals": 1}]},
                   {"key": "V2", "assert": [{"id": "entry", "type": "jsonEquals", "path": "$.entryStatus", "equals": 2}]}])
        rows = [{"vouId": "V2", "entryStatus": 2}, {"vouId": "V1", "entryStatus": 1}]
        result = run_readback(rows, scenario)
        self.assertEqual("PASS", result["status"], result)


class R2NegChannelAndDeleteTests(unittest.TestCase):
    def test_r2_neg_10_non_collect_upload_type_mismatch_rejects(self):
        result, _ = run_case("G03-CH02")
        self.assertEqual("PASS", result["status"], result)
        delete = step(result, "delete")
        self.assertEqual(200, delete["httpStatus"])

    def test_r2_neg_11_non_collect_org_mismatch_branches(self):
        invisible, _ = run_case("G03-CH03")
        self.assertEqual("PASS", invisible["status"], invisible)
        mismatch, _ = run_case("G03-CH03-6009")
        self.assertEqual("PASS", mismatch["status"], mismatch)

    def test_r2_neg_12_collect_direct_unlink_succeeds_and_voucher_remains(self):
        result, _ = run_case("G03-CH06")
        self.assertEqual("PASS", result["status"], result)
        after = step(result, "snapshot-after-delete")
        row = after["readbackData"][0]
        self.assertEqual(0, row["isDeleted"])
        self.assertIsNone(row["userId"])
        self.assertIsNone(row["userName"])
        self.assertEqual(1, row["uploadType"])
        self.assertEqual("PASS", after["readbackIdentity"]["result"])

    def test_r2_neg_13_unlink_wrongly_logical_deleted_blocks(self):
        result, _ = run_case("G03-CH06", g03_gate.MockEvcsp(faults={"unlink_sets_deleted": True}))
        self.assertEqual("BLOCK", result["status"])
        self.assertIn("afterDelete-isDeleted", "".join(step(result, "snapshot-after-delete")["failed"]))

    def test_r2_neg_14_unlink_user_id_still_present_blocks(self):
        result, _ = run_case("G03-CH06", g03_gate.MockEvcsp(faults={"unlink_keeps_user_id": True}))
        self.assertEqual("BLOCK", result["status"])
        self.assertIn("afterDelete-userId", "".join(step(result, "snapshot-after-delete")["failed"]))

    def test_r2_neg_15_unlink_user_name_still_present_blocks(self):
        result, _ = run_case("G03-CH06", g03_gate.MockEvcsp(faults={"unlink_keeps_user_name": True}))
        self.assertEqual("BLOCK", result["status"])
        self.assertIn("afterDelete-userName", "".join(step(result, "snapshot-after-delete")["failed"]))

    def test_r2_neg_16_logical_delete_only_unlinked_blocks(self):
        result, _ = run_case("G03-CH05", g03_gate.MockEvcsp(faults={"logical_delete_unlinks_only": True}))
        self.assertEqual("BLOCK", result["status"])
        self.assertIn("afterDelete-isDeleted", "".join(step(result, "snapshot-after-delete")["failed"]))

    def test_r2_neg_17_collect_mail_voucher_logical_delete(self):
        result, _ = run_case("G03-CH05")
        self.assertEqual("PASS", result["status"], result)
        row = step(result, "snapshot-after-delete")["readbackData"][0]
        self.assertEqual(1, row["isDeleted"])
        self.assertEqual(3, row["uploadType"])

    def test_r2_neg_18_collect_mixed_batch_checked_per_voucher(self):
        result, _ = run_case("G03-COLLECT-MIXED")
        self.assertEqual("PASS", result["status"], result)
        after = step(result, "snapshot-after-delete")
        rows = {row["vouId"]: row for row in after["readbackData"]}
        mail_id = result["context"]["vouId1"]
        direct_id = result["context"]["vouId2"]
        self.assertEqual(1, rows[mail_id]["isDeleted"])
        self.assertEqual("user-1", rows[mail_id]["userId"])
        self.assertEqual(0, rows[direct_id]["isDeleted"])
        self.assertIsNone(rows[direct_id]["userId"])
        self.assertIsNone(rows[direct_id]["userName"])
        self.assertTrue(all(item["status"] == "PASS" for item in after["byIdResults"]))
        swapped, _ = run_case("G03-COLLECT-MIXED", g03_gate.MockEvcsp(faults={"mixed_swap": True}))
        self.assertEqual("BLOCK", swapped["status"])
        failed_ids = {item["key"] for item in step(swapped, "snapshot-after-delete")["byIdResults"] if item["status"] == "BLOCK"}
        self.assertEqual(2, len(failed_ids))

    def test_r2_neg_19_reject_delete_but_deleted_blocks(self):
        result, _ = run_case("G03-CH02", g03_gate.MockEvcsp(faults={"reject_deletes_target": True}))
        self.assertEqual("BLOCK", result["status"])
        self.assertIn("afterDelete-isDeleted", "".join(step(result, "snapshot-after-delete")["failed"]))

    def test_r2_neg_20_reject_unlink_but_cleared_blocks(self):
        result, _ = run_case("G03-CH07", g03_gate.MockEvcsp(faults={"reject_clears_unlink": True}))
        self.assertEqual("BLOCK", result["status"])
        failed = "".join(step(result, "snapshot-after-delete")["failed"])
        self.assertIn("afterDelete-userId", failed)
        self.assertIn("afterDelete-userName", failed)


class R2NegAssetEncodingTests(unittest.TestCase):
    def _bad(self, mutate):
        assets = business_assets.load_assets()
        broken = copy.deepcopy(assets)
        mutate(broken)
        errors, _ = business_assets.validate_assets(broken)
        return errors

    def test_r2_neg_21_json_object_key_mojibake_fails(self):
        bad_key = "外部开放-测试分类".encode("utf-8").decode("latin-1")

        def mutate(assets):
            assets["interfaces"]["summary"]["categories"][bad_key] = 1

        errors = self._bad(mutate)
        self.assertTrue(any("MOJIBAKE" in e and "scope=key" in e for e in errors), errors)
        self.assertTrue(any("summary.categories" in e and "codes=U+" in e for e in errors), errors)

    def test_r2_neg_22_english_class_with_encoded_chinese_punctuation_fails(self):
        punct = "、".encode("utf-8").decode("latin-1")

        def mutate(assets):
            assets["rules"]["rules"][0]["basis"] = "EVoucherQueryDTO" + punct + "deleteVoucher"

        errors = self._bad(mutate)
        self.assertTrue(any("MOJIBAKE" in e and "field=basis" in e and "EVoucherQueryDTO" in e for e in errors), errors)
        self.assertTrue(any("field=basis" in e and "codes=U+" in e for e in errors), errors)


class R207ValidatorEncodingTests(unittest.TestCase):
    def _validate_with(self, mutate):
        assets = business_assets.load_assets()
        broken = copy.deepcopy(assets)
        mutate(broken)
        errors, _ = business_assets.validate_assets(broken)
        return errors

    def test_normal_chinese_and_dunhao_allowed(self):
        assets = business_assets.load_assets()
        broken = copy.deepcopy(assets)
        broken["rules"]["rules"][0]["basis"] = "凭证、票据（正常中文标点）；é、ü 正常多语言 — ① €"
        errors, _ = business_assets.validate_assets(broken)
        self.assertEqual([], errors)
        self.assertIsNone(business_assets.content_issue("凭证、票据。正常中文"))
        self.assertIsNone(business_assets.content_issue("Café — résumé、naïve、Straße、①、€"))

    def test_encoded_dunhao_fails(self):
        bad = "EVoucherQueryDTO" + "、".encode("utf-8").decode("latin-1") + "delete"
        self.assertEqual("MOJIBAKE", business_assets.content_issue(bad))
        errors = self._validate_with(lambda a: a["rules"]["rules"][0].__setitem__("basis", "EVoucherQueryDTO" + "、".encode("utf-8").decode("latin-1") + "delete"))
        self.assertTrue(any("MOJIBAKE" in e and "field=basis" in e for e in errors), errors)

    def test_control_characters_and_replacement_char_fail(self):
        for text, expected in (("bad\u007ftext", "CONTROL_CHAR"),
                               ("bad\u0080text", "CONTROL_CHAR"),
                               ("bad\u009ftext", "CONTROL_CHAR"),
                               ("bad�text", "REPLACEMENT_CHAR")):
            self.assertEqual(expected, business_assets.content_issue(text), repr(text))
        errors = self._validate_with(lambda a: a["rules"]["rules"][0].__setitem__("name", "嵌套\u009f控制"))
        self.assertTrue(any("CONTROL_CHAR" in e and "U+009F" in e and "field=name" in e for e in errors), errors)

    def test_nested_object_key_and_nested_control_fail(self):
        def mutate(assets):
            assets["interfaces"]["summary"]["nested"] = {"ok": {"bad\u007fkey": "值"}}
            assets["scenarios"]["scenarios"][0]["inputData"] = {"outer": {"inner": ["ok", "x\u0085y"]}}

        errors = self._validate_with(mutate)
        self.assertTrue(any("CONTROL_CHAR" in e and "scope=key" in e and "U+007F" in e for e in errors), errors)
        self.assertTrue(any("CONTROL_CHAR" in e and "inputData.outer.inner[1]" in e for e in errors), errors)

    def test_all_repository_assets_and_mirrors_have_no_issue(self):
        assets = business_assets.load_assets()
        errors, summary = business_assets.validate_assets(assets, business_assets.load_ledgers())
        self.assertEqual([], errors)
        self.assertEqual(33, summary["interfaces"])
        for asset in assets.values():
            for path, text in business_assets._walk_strings(asset):
                self.assertIsNone(business_assets.content_issue(text), f"{path}: {text[:60]}")
        # Recovered category keys preserve all 33 interfaces by category count.
        categories = assets["interfaces"]["summary"]["categories"]
        self.assertEqual(33, sum(categories.values()))
        self.assertIn("外部开放-公务之家", categories)
        self.assertIn("外部开放-凭证业务-已覆盖", categories)


if __name__ == "__main__":
    unittest.main()
