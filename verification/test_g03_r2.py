import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "B"))

from analysis import business_assets, g03_gate, scenario_runner


def body(code="0000", **extra):
    payload = {"code": code}
    payload.update(extra)
    return 200, json.dumps(payload, ensure_ascii=False).encode()


class FixedReadback:
    def __init__(self, rows):
        self.rows = rows

    def query(self, name, params=()):
        return self.rows


class R201HttpStatusTests(unittest.TestCase):
    def run_scenario(self, send, scenario=None, readback=None, context=None):
        scenario = scenario or {"id": "HTTP", "steps": [{
            "id": "op", "role": "business", "method": "POST", "path": "/api/external/deleteVoucher",
            "body": {"vouIds": ["V1"]},
            "assert": [{"id": "code", "type": "jsonEquals", "path": "$.code", "equals": "0000"}],
        }]}
        runner = scenario_runner.ScenarioRunner(send=send, readback=readback)
        return runner.run(scenario, "http://127.0.0.1", context or {}, requirements=None)

    def test_http200_correct_code_passes(self):
        result = self.run_scenario(lambda *a: body())
        self.assertEqual("PASS", result["status"], result)
        step = result["steps"][0]
        self.assertEqual(200, step["httpStatus"])
        self.assertEqual("2xx", step["expectedHttpStatus"])
        self.assertTrue(step["httpStatusOk"])

    def test_http500_success_code_blocks_with_diagnostics(self):
        result = self.run_scenario(lambda *a: (500, json.dumps({"code": "0000", "reason": "删除成功"}).encode()))
        self.assertEqual("BLOCK", result["status"])
        step = result["steps"][0]
        self.assertEqual(500, step["httpStatus"])
        self.assertEqual("2xx", step["expectedHttpStatus"])
        self.assertFalse(step["httpStatusOk"])
        self.assertTrue(any("HTTP_STATUS_MISMATCH:actual=500:expected=2xx" in f for f in step["failed"]))
        self.assertEqual("HTTP_STATUS_MISMATCH", result["reason"])
        self.assertEqual("op", step["id"])

    def test_http500_business_reject_code_still_blocks_without_explicit_allow(self):
        result = self.run_scenario(lambda *a: (500, json.dumps({"code": "6010", "reason": "删除失败：凭证状态为已使用无法删除"}, ensure_ascii=False).encode()),
                                   scenario={"id": "REJECT", "steps": [{
                                       "id": "delete", "role": "business", "method": "POST", "path": "/x",
                                       "assert": [{"type": "jsonEquals", "path": "$.code", "equals": "6010"}]}]})
        self.assertEqual("BLOCK", result["status"])
        self.assertEqual("HTTP_STATUS_MISMATCH", result["reason"])

    def test_http403_explicit_status_allows(self):
        scenario = {"id": "FORBIDDEN", "steps": [{
            "id": "delete", "role": "business", "method": "POST", "path": "/x",
            "expectedHttpStatus": 403,
            "assert": [{"type": "jsonEquals", "path": "$.code", "equals": "FORBIDDEN"},
                       {"type": "httpStatus", "equals": 403}],
        }]}
        result = self.run_scenario(lambda *a: (403, json.dumps({"code": "FORBIDDEN"}).encode()), scenario=scenario)
        self.assertEqual("PASS", result["status"], result)
        self.assertEqual(403, result["steps"][0]["httpStatus"])
        self.assertEqual([403], result["steps"][0]["expectedHttpStatus"])

    def test_http500_explicit_httpstatus_assertion_allows_only_that_code(self):
        scenario = {"id": "ALLOW500", "steps": [{
            "id": "op", "role": "business", "method": "POST", "path": "/x",
            "assert": [{"type": "httpStatus", "equals": 500},
                       {"type": "jsonEquals", "path": "$.code", "equals": "UPSTREAM"}],
        }]}
        ok = self.run_scenario(lambda *a: (500, json.dumps({"code": "UPSTREAM"}).encode()), scenario=scenario)
        self.assertEqual("PASS", ok["status"], ok)
        bad = self.run_scenario(lambda *a: (500, json.dumps({"code": "0000"}).encode()), scenario=scenario)
        self.assertEqual("BLOCK", bad["status"])

    def test_http200_wrong_business_code_blocks(self):
        result = self.run_scenario(lambda *a: body("9999"))
        self.assertEqual("BLOCK", result["status"])
        self.assertEqual("ASSERTION_FAILED", result["reason"])

    def test_http200_success_text_only_incomplete(self):
        for assertions in (
            [{"type": "bodyContains", "value": "成功"}],
            [{"type": "httpStatus", "equals": 200}, {"type": "bodyContains", "value": "成功"}],
        ):
            scenario = {"id": "TEXT_ONLY", "steps": [{
                "id": "op", "role": "business", "method": "POST", "path": "/x", "assert": assertions,
            }]}
            result = self.run_scenario(lambda *a: body(message="操作成功"), scenario=scenario)
            self.assertEqual("INCOMPLETE", result["status"], assertions)
            self.assertIn("MISSING_ASSERTION", result["reason"])

    def test_network_or_executor_exception_incomplete(self):
        def broken(*args):
            raise OSError("connection reset")
        result = self.run_scenario(broken)
        self.assertEqual("INCOMPLETE", result["status"])
        self.assertIn("HTTP_EXCEPTION", result["reason"])

    def test_explicit_expected_status_conflict_with_response_blocks(self):
        scenario = {"id": "EXPECT403", "steps": [{
            "id": "op", "role": "business", "method": "POST", "path": "/x",
            "expectedHttpStatus": 403,
            "assert": [{"type": "jsonEquals", "path": "$.code", "equals": "0000"}],
        }]}
        result = self.run_scenario(lambda *a: body(), scenario=scenario)
        self.assertEqual("BLOCK", result["status"])
        self.assertEqual("HTTP_STATUS_MISMATCH", result["reason"])
        self.assertEqual([403], result["steps"][0]["expectedHttpStatus"])

    def test_readback_only_step_has_no_http_status_requirement(self):
        scenario = {"id": "RB_ONLY", "steps": [{
            "id": "rb", "role": "readback",
            "readback": {
                "query": "state", "params": ["V1"],
                "identity": {"mode": "id_set", "field": "vouId", "expected": ["V1"]},
                "assert": [{"id": "deleted", "type": "jsonEquals", "path": "$[0].isDeleted", "equals": 0}],
            },
        }]}
        result = self.run_scenario(lambda *a: (_ for _ in ()).throw(AssertionError("HTTP must not be called")),
                                   scenario=scenario, readback=FixedReadback([{"vouId": "V1", "isDeleted": 0}]))
        self.assertEqual("PASS", result["status"], result)
        self.assertNotIn("httpStatus", result["steps"][0])


class R202ReadbackIdentityTests(unittest.TestCase):
    def base(self, identity=None, expected=None):
        rb = {"query": "voucherState", "params": ["V1"],
              "assert": [{"id": "deleted", "type": "jsonEquals", "path": "$[0].isDeleted", "equals": 0}]}
        if identity is not False:
            rb["identity"] = identity or {"mode": "id_set", "field": "vouId", "expected": expected or ["V1"]}
        return {"id": "ID", "steps": [{
            "id": "rb", "role": "readback", "readback": rb,
        }]}

    def run_rb(self, rows, scenario):
        runner = scenario_runner.ScenarioRunner(readback=FixedReadback(rows))
        return runner.run(scenario, "http://127.0.0.1", {})

    def test_single_wrong_voucher_id_blocks_with_evidence(self):
        result = self.run_rb([{"vouId": "OTHER", "isDeleted": 0}], self.base())
        self.assertEqual("BLOCK", result["status"])
        step = result["steps"][0]
        self.assertEqual("READBACK_IDENTITY_MISMATCH", result["reason"])
        identity = step["readbackIdentity"]
        self.assertEqual(["V1"], identity["expectedIds"])
        self.assertEqual(["OTHER"], identity["actualIds"])
        self.assertEqual("voucherState", identity["query"])
        self.assertEqual(["V1"], identity["params"])
        self.assertEqual("MISMATCH", identity["result"])
        self.assertEqual("rb", identity["stepId"])
        self.assertIn("READBACK_IDENTITY", "".join(step["failed"]))

    def test_all_35_rows_replaced_with_other_blocks(self):
        expected = [f"V{i:03d}" for i in range(1, 36)]
        rb = {"query": "voucherStates", "params": expected, "minRows": 35,
              "identity": {"mode": "id_set", "field": "vouId", "expected": expected},
              "assert": [{"id": "deleted", "type": "jsonEquals", "path": "$[0].isDeleted", "equals": 0}]}
        scenario = {"id": "BATCH35", "steps": [{"id": "rb", "role": "readback", "readback": rb}]}
        rows = [{"vouId": "OTHER", "isDeleted": 0} for _ in range(35)]
        result = self.run_rb(rows, scenario)
        self.assertEqual("BLOCK", result["status"])
        identity = result["steps"][0]["readbackIdentity"]
        self.assertEqual(35, len(identity["actualIds"]))
        self.assertEqual(35, len(identity["missing"]))
        self.assertEqual(1, len(identity["duplicates"] if "duplicates" in identity else ["OTHER"]))
        self.assertEqual("MISMATCH", identity["result"])
        ok_rows = [{"vouId": vid, "isDeleted": 0} for vid in reversed(expected)]
        self.assertEqual("PASS", self.run_rb(ok_rows, scenario)["status"])

    def test_missing_identity_config_or_field_cannot_pass(self):
        no_identity = self.run_rb([{"vouId": "V1", "isDeleted": 0}], self.base(identity=False))
        self.assertEqual("INCOMPLETE", no_identity["status"])
        self.assertEqual("READBACK_IDENTITY_PROOF_MISSING", no_identity["reason"])
        missing_field = self.run_rb([{"isDeleted": 0}], self.base())
        self.assertEqual("INCOMPLETE", missing_field["status"])
        self.assertEqual("READBACK_IDENTITY_FIELD_MISSING", missing_field["reason"])
        bad_rb = self.base()
        bad_rb["steps"][0]["readback"]["identity"] = {"mode": "id_set", "field": "vouId", "expected": []}
        self.assertEqual("INCOMPLETE", self.run_rb([{"vouId": "V1", "isDeleted": 0}], bad_rb)["status"])

    def test_query_binding_for_aggregate_requires_controlled_params(self):
        def scenario(params, expected_params, description="count rows bound to target voucherId"):
            identity = {"mode": "query_binding", "expectedParams": expected_params, "description": description}
            return {"id": "AGG", "steps": [{"id": "rb", "role": "readback", "readback": {
                "query": "entryCount", "params": params, "identity": identity,
                "assert": [{"id": "count", "type": "jsonEquals", "path": "$[0].entryCount", "equals": 1}],
            }}]}

        rows = [{"vouId": "V1", "entryCount": 1}]
        ok = self.run_rb(rows, scenario(["V1"], ["V1"]))
        self.assertEqual("PASS", ok["status"], ok)
        identity = ok["steps"][0]["readbackIdentity"]
        self.assertEqual("query_binding", identity["mode"])
        self.assertEqual(["V1"], identity["expectedParams"])
        self.assertEqual(["V1"], identity["actualParams"])
        self.assertEqual("PASS", identity["result"])
        bad = self.run_rb(rows, scenario(["V2"], ["V1"]))
        self.assertEqual("BLOCK", bad["status"])
        self.assertEqual("READBACK_IDENTITY_BINDING_MISMATCH", bad["reason"])
        no_desc = self.run_rb(rows, scenario(["V1"], ["V1"], description=""))
        self.assertEqual("INCOMPLETE", no_desc["status"])
        no_params = self.run_rb(rows, scenario([], ["V1"]))
        self.assertEqual("BLOCK", no_params["status"])


class R203BatchSetTests(unittest.TestCase):
    def scenario(self, expected, by_id_expected=None):
        rb = {"query": "voucherStates", "params": expected, "minRows": len(expected),
              "identity": {"mode": "id_set", "field": "vouId", "expected": expected},
              "assert": [] if by_id_expected else [{"id": "deleted", "type": "jsonEquals", "path": "$[0].isDeleted", "equals": 0}]}
        if by_id_expected:
            rb["byId"] = [{"key": vid, "assert": [
                {"id": "entry", "type": "jsonEquals", "path": "$.entryStatus", "equals": value}]}
                for vid, value in by_id_expected.items()]
        return {"id": "BATCH", "steps": [{"id": "rb", "role": "readback", "readback": rb}]}

    def run_rb(self, rows, scenario):
        return scenario_runner.ScenarioRunner(readback=FixedReadback(rows)).run(scenario, "http://127.0.0.1", {})

    def test_exact_set_passes_order_insensitive(self):
        rows = [{"vouId": "V3", "isDeleted": 0}, {"vouId": "V1", "isDeleted": 0}, {"vouId": "V2", "isDeleted": 0}]
        self.assertEqual("PASS", self.run_rb(rows, self.scenario(["V1", "V2", "V3"]))["status"])

    def test_missing_extra_duplicate_blocks(self):
        scenario = self.scenario(["V1", "V2", "V3"])
        cases = {
            "missing": [{"vouId": "V1", "isDeleted": 0}, {"vouId": "V2", "isDeleted": 0}],
            "extra": [{"vouId": "V1", "isDeleted": 0}, {"vouId": "V2", "isDeleted": 0},
                      {"vouId": "V3", "isDeleted": 0}, {"vouId": "V4", "isDeleted": 0}],
            "duplicate": [{"vouId": "V1", "isDeleted": 0}, {"vouId": "V2", "isDeleted": 0},
                          {"vouId": "V2", "isDeleted": 0}, {"vouId": "V3", "isDeleted": 0}],
            "same_length_wrong_ids": [{"vouId": "V1", "isDeleted": 0}, {"vouId": "V2", "isDeleted": 0},
                                      {"vouId": "V9", "isDeleted": 0}],
        }
        for name, rows in cases.items():
            result = self.run_rb(rows, scenario)
            self.assertEqual("BLOCK", result["status"], name)
            self.assertEqual("READBACK_IDENTITY_MISMATCH" if name != "duplicate" else "READBACK_IDENTITY_DUPLICATE",
                             result["reason"], name)
        dup = self.run_rb(cases["duplicate"], scenario)
        self.assertEqual(["V2"], dup["steps"][0]["readbackIdentity"]["duplicates"])
        missing = self.run_rb(cases["missing"], scenario)
        self.assertEqual(["V3"], missing["steps"][0]["readbackIdentity"]["missing"])
        extra = self.run_rb(cases["extra"], scenario)
        self.assertEqual(["V4"], extra["steps"][0]["readbackIdentity"]["extra"])

    def test_by_id_mapping_not_positional(self):
        rows = [{"vouId": "V2", "entryStatus": 1}, {"vouId": "V1", "entryStatus": 2}]
        ok = self.run_rb(rows, self.scenario(["V1", "V2"], {"V1": 2, "V2": 1}))
        self.assertEqual("PASS", ok["status"], ok)
        swapped = [{"vouId": "V1", "entryStatus": 1}, {"vouId": "V2", "entryStatus": 2}]
        bad = self.run_rb(swapped, self.scenario(["V1", "V2"], {"V1": 2, "V2": 1}))
        self.assertEqual("BLOCK", bad["status"])
        failed = bad["steps"][0]["byIdResults"]
        self.assertTrue(all(item["status"] == "BLOCK" for item in failed))
        self.assertIn("V1:entry", "".join(bad["steps"][0]["failed"]))
        self.assertIn("V2:entry", "".join(bad["steps"][0]["failed"]))


class R204R205AssetsTests(unittest.TestCase):
    def test_decision_table_channel_and_delete_behavior_model(self):
        table = json.loads((ROOT / "B/assets/evcsp/business/g03-decision-table.json").read_text(encoding="utf-8"))
        self.assertIn("渠道", table["title"])
        self.assertEqual({"LOGICAL_DELETE", "UNLINK_PERSONAL_FOLDER", "REJECT_DELETE"},
                         set(table["deleteBehaviorTypes"]))
        self.assertIn("collect", table["channelModel"])
        self.assertFalse(table["channelModel"]["collect"]["externalEntryReachable"])
        rows = {row["caseId"]: row for row in table["rows"]}
        behaviors = {row["deleteBehavior"] for row in rows.values()}
        self.assertEqual({"LOGICAL_DELETE", "UNLINK_PERSONAL_FOLDER", "REJECT_DELETE"}, behaviors)
        for row in rows.values():
            self.assertIn("externalReachable", row)
            self.assertTrue(row.get("postReadbackFields"), row["caseId"])
            self.assertTrue(row.get("preconditionFields"), row["caseId"])
        self.assertEqual("UNLINK_PERSONAL_FOLDER", rows["G03-C15"]["deleteBehavior"])
        self.assertFalse(rows["G03-C15"]["externalReachable"])
        self.assertIn("userId", rows["G03-C15"]["postReadbackFields"])
        self.assertIn("userName", rows["G03-C15"]["postReadbackFields"])
        self.assertIn("isDeleted", rows["G03-C15"]["postReadbackFields"])
        self.assertEqual("LOGICAL_DELETE", rows["G03-C14"]["deleteBehavior"])
        self.assertFalse(rows["G03-C14"]["externalReachable"])
        # No mandatory whole-row comparison / updateTime equality requirement.
        for row in rows.values():
            self.assertNotIn("allFields", row)
            self.assertNotIn("updateTime", row.get("postReadbackFields", []))
        self.assertIn("sourceBaseline", table)
        self.assertEqual("f443a262d7031029e3a84a19ddb7aae6b94c197e", table["sourceBaseline"])

    def test_punctuation_only_residual_mojibake_detected(self):
        assets = business_assets.load_assets()
        broken = copy.deepcopy(assets)
        punct = "、".encode("utf-8").decode("latin-1")
        broken["rules"]["rules"][0]["basis"] = "凭证" + punct + "删除约束"
        errors, _ = business_assets.validate_assets(broken)
        self.assertTrue(any("MOJIBAKE" in e for e in errors), errors)
        self.assertEqual(["、"], business_assets.mojibake_fragments(punct))
        # Repository assets contain no residual mojibake after punctuation fix.
        for asset in assets.values():
            for _, text in business_assets._walk_strings(asset):
                self.assertIsNone(business_assets.content_issue(text), text[:80])


if __name__ == "__main__":
    unittest.main()
