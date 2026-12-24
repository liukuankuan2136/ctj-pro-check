import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "B"))

from analysis import g03_gate, scenario_runner


class G03SimulatedGateTests(unittest.TestCase):
    def test_g03_simulated_suite_passes_with_evidence(self):
        evidence = g03_gate.run_g03()
        self.assertEqual("PASS", evidence["status"], [r.get("reason") for r in evidence["results"]])
        self.assertEqual("SIMULATED_MOCK", evidence["evidenceKind"])
        self.assertEqual("票据渠道删除与状态约束门禁", evidence["gateName"])
        self.assertTrue(evidence["notRealBusinessAcceptance"])
        self.assertEqual(21, len(evidence["results"]))
        self.assertTrue(evidence["runId"])
        self.assertTrue(any("REAL_ENV_NOT_RUN" in gap for gap in evidence["gaps"]))
        self.assertTrue(any("COLLECT_BRANCH_EXTERNAL_ENTRY_NOT_REACHABLE" in gap for gap in evidence["gaps"]))
        sim = evidence["channelSimulation"]
        self.assertFalse(sim["collectExternalEntryReachable"])
        self.assertIn("G03-CH06", sim["collectContextInjectionCases"])
        self.assertIn("G03-SF0013", sim["externalNonCollectCases"])
        # Explicit source-backed fields by business ID, not whole-row snapshot equality.
        delete_case = next(r for r in evidence["results"] if r["scenarioId"] == "G03-SF0013")
        before_update = next(s for s in delete_case["steps"] if s["id"] == "snapshot-after-update")
        after = next(s for s in delete_case["steps"] if s["id"] == "snapshot-after-delete")
        self.assertEqual("PASS", before_update["readbackIdentity"]["result"])
        self.assertEqual("PASS", after["readbackIdentity"]["result"])
        self.assertEqual(["V0001"], after["readbackIdentity"]["actualIds"])
        self.assertEqual("voucherState", after["readbackIdentity"]["query"])
        self.assertEqual(["V0001"], after["readbackIdentity"]["params"])
        self.assertEqual("PASS", after["byIdResults"][0]["status"])
        self.assertEqual(0, after["readbackData"][0]["isDeleted"])
        self.assertEqual(1, after["readbackData"][0]["entryStatus"])
        self.assertEqual(2, after["byIdAssertions"])

    def test_channel_cases_present_with_delete_behavior(self):
        config, _ = g03_gate.load_definition()
        cases = {c["id"]: c for c in config["cases"]}
        for case_id in ("G03-CH02", "G03-CH03", "G03-CH09", "G03-CH10", "G03-CH11"):
            self.assertIn(case_id, cases)
            self.assertIn(cases[case_id]["deleteBehavior"],
                          {"LOGICAL_DELETE", "UNLINK_PERSONAL_FOLDER", "REJECT_DELETE"})
        ch = {row["id"]: row for row in config["channelScenarios"]}
        self.assertEqual(11, len(ch))
        self.assertTrue(ch["CH01"]["externalReachable"])
        for unreachable in ("CH04", "CH05", "CH06", "CH07", "CH08"):
            self.assertFalse(ch[unreachable]["externalReachable"])
            self.assertTrue(ch[unreachable]["simulationReachable"])
            self.assertEqual("COLLECT_CONTEXT_INJECTION", ch[unreachable]["simulationMode"])
            self.assertTrue(ch[unreachable]["coverageGap"].startswith("EXTERNAL_ENTRY_NOT_REACHABLE"))
            self.assertTrue(ch[unreachable]["executableCases"])
        self.assertEqual("UNLINK_PERSONAL_FOLDER", ch["CH06"]["deleteBehavior"])
        self.assertEqual("LOGICAL_DELETE", ch["CH05"]["deleteBehavior"])
        self.assertEqual("REJECT_DELETE", ch["CH07"]["deleteBehavior"])

    def test_http_500_with_success_body_blocks(self):
        mock = g03_gate.MockEvcsp(faults={"http500_on_delete": True})
        evidence = g03_gate.run_g03(mock=mock)
        self.assertEqual("BLOCK", evidence["status"])
        result = next(r for r in evidence["results"] if r["scenarioId"] == "G03-SF0001")
        self.assertEqual("BLOCK", result["status"])
        delete = next(s for s in result["steps"] if s["id"] == "delete")
        self.assertEqual(500, delete["httpStatus"])
        self.assertEqual([200], delete["expectedHttpStatus"])
        self.assertFalse(delete["httpStatusOk"])
        self.assertTrue(any("HTTP_STATUS_MISMATCH" in f for f in delete["failed"]))
        self.assertEqual("HTTP_STATUS_MISMATCH", result["reason"])

    def test_readback_wrong_id_blocks_single_and_batch(self):
        mock = g03_gate.MockEvcsp(faults={"readback_wrong_id": True})
        evidence = g03_gate.run_g03(mock=mock)
        self.assertEqual("BLOCK", evidence["status"])
        single = next(r for r in evidence["results"] if r["scenarioId"] == "G03-SF0001")
        self.assertEqual("BLOCK", single["status"])
        before = next(s for s in single["steps"] if s["id"] == "snapshot-before")
        self.assertEqual("MISMATCH", before["readbackIdentity"]["result"])
        self.assertEqual([single["context"]["vouId1"]], before["readbackIdentity"]["expectedIds"])
        self.assertEqual(["OTHER"], before["readbackIdentity"]["actualIds"])
        self.assertEqual("READBACK_IDENTITY_MISMATCH", before["reason"])
        self.assertEqual("snapshot-before", before["readbackIdentity"]["stepId"])
        batch = next(r for r in evidence["results"] if r["scenarioId"] == "G03-SF0002")
        self.assertEqual("BLOCK", batch["status"])
        batch_before = next(s for s in batch["steps"] if s["id"] == "snapshot-before")
        self.assertEqual(["OTHER", "OTHER", "OTHER"], batch_before["readbackIdentity"]["actualIds"])
        self.assertIn("READBACK_IDENTITY", "".join(batch_before["failed"]))

    def test_readback_batch_set_integrity_mutations(self):
        cases = {
            "readback_reorder": "PASS",
            "readback_duplicate": "BLOCK",
            "readback_extra": "BLOCK",
            "readback_drop": "BLOCK",
            "readback_missing_field": "INCOMPLETE",
        }
        for fault, expected in cases.items():
            mock = g03_gate.MockEvcsp(faults={fault: True})
            evidence = g03_gate.run_g03(mock=mock)
            self.assertEqual(expected, evidence["status"], fault)
            batch = next(r for r in evidence["results"] if r["scenarioId"] == "G03-SF0002")
            self.assertEqual(expected, batch["status"], fault)
            if expected != "PASS":
                step = next(s for s in batch["steps"] if s["id"] == "snapshot-before")
                self.assertNotEqual("PASS", step["status"], fault)
                if fault == "readback_duplicate":
                    self.assertEqual("READBACK_IDENTITY_DUPLICATE", step["reason"])
                    self.assertTrue(step["readbackIdentity"]["duplicates"])
                if fault == "readback_missing_field":
                    self.assertEqual("READBACK_IDENTITY_FIELD_MISSING", step["reason"])

    def test_failure_reported_but_data_deleted_blocks(self):
        mock = g03_gate.MockEvcsp(faults={"report_fail_but_delete": True})
        evidence = g03_gate.run_g03(mock=mock)
        self.assertEqual("BLOCK", evidence["status"])
        blocked = [r["scenarioId"] for r in evidence["results"] if r["status"] == "BLOCK"]
        self.assertIn("G03-SF0013", blocked)
        self.assertIn("G03-SF0014", blocked)
        self.assertIn("G03-CH11", blocked)

    def test_success_reported_but_not_deleted_blocks(self):
        mock = g03_gate.MockEvcsp(faults={"report_success_no_delete": True})
        evidence = g03_gate.run_g03(mock=mock)
        self.assertEqual("BLOCK", evidence["status"])
        self.assertIn("G03-SF0001", [r["scenarioId"] for r in evidence["results"] if r["status"] == "BLOCK"])

    def test_status_update_noop_blocks(self):
        mock = g03_gate.MockEvcsp(faults={"update_noop": True})
        evidence = g03_gate.run_g03(mock=mock)
        self.assertEqual("BLOCK", evidence["status"])
        self.assertIn("G03-SF0013", [r["scenarioId"] for r in evidence["results"] if r["status"] == "BLOCK"])

    def test_readback_unavailable_incomplete(self):
        mock = g03_gate.MockEvcsp(faults={"readback_unavailable": True})
        evidence = g03_gate.run_g03(mock=mock)
        self.assertEqual("INCOMPLETE", evidence["status"])
        self.assertTrue(any("READBACK_FAILED" in (r.get("reason") or "") for r in evidence["results"]))

    def test_readback_empty_blocks(self):
        mock = g03_gate.MockEvcsp(faults={"readback_empty": True})
        evidence = g03_gate.run_g03(mock=mock)
        self.assertEqual("BLOCK", evidence["status"])

    def test_initial_state_mismatch_blocks(self):
        mock = g03_gate.MockEvcsp(initial_override={"entryStatus": 1})
        evidence = g03_gate.run_g03(mock=mock)
        self.assertEqual("BLOCK", evidence["status"])
        self.assertIn("G03-SF0013", [r["scenarioId"] for r in evidence["results"] if r["status"] == "BLOCK"])

    def test_missing_required_assertion_in_manifest_incomplete(self):
        config, requirements = g03_gate.load_definition()
        case = next(c for c in config["cases"] if c["id"] == "G03-SF0013")
        scenario = g03_gate.build_scenario(case)
        scenario = copy.deepcopy(scenario)
        delete = next(s for s in scenario["steps"] if s["id"] == "delete")
        delete["assert"] = [a for a in delete["assert"] if a.get("id") != "delete-text"]
        mock = g03_gate.MockEvcsp()
        result = scenario_runner.ScenarioRunner(send=mock.send, readback=mock.readback).run(
            scenario, "http://simulated.local", g03_gate.DEFAULT_CONTEXT,
            requirements=requirements["G03-SF0013"])
        self.assertEqual("INCOMPLETE", result["status"])
        self.assertEqual("REQUIRED_ASSERTION_MISSING", result["reason"])

    def test_missing_required_readback_identity_in_manifest_incomplete(self):
        config, requirements = g03_gate.load_definition()
        case = next(c for c in config["cases"] if c["id"] == "G03-SF0001")
        scenario = g03_gate.build_scenario(case)
        scenario = copy.deepcopy(scenario)
        before = next(s for s in scenario["steps"] if s["id"] == "snapshot-before")
        before["readback"].pop("identity")
        mock = g03_gate.MockEvcsp()
        result = scenario_runner.ScenarioRunner(send=mock.send, readback=mock.readback).run(
            scenario, "http://simulated.local", g03_gate.DEFAULT_CONTEXT,
            requirements=requirements["G03-SF0001"])
        self.assertEqual("INCOMPLETE", result["status"])
        self.assertEqual("REQUIRED_ASSERTION_MISSING", result["reason"])
        self.assertTrue(any("READBACK_IDENTITY" in g for g in result["gaps"]), result["gaps"])

    def test_missing_required_scenario_in_suite_incomplete(self):
        config, requirements = g03_gate.load_definition()
        scenarios = [g03_gate.build_scenario(c) for c in config["cases"] if c["id"] != "G03-SF0013"]
        reqs = {k: v for k, v in requirements.items() if k != "G03-SF0013"}
        reqs["G03-SF0013"] = requirements["G03-SF0013"]
        mock = g03_gate.MockEvcsp()
        suite = scenario_runner.run_suite(scenarios, reqs, "http://simulated.local",
                                          send=mock.send, readback=mock.readback,
                                          contexts={c["id"]: g03_gate.DEFAULT_CONTEXT for c in config["cases"]})
        self.assertEqual("INCOMPLETE", suite["status"])
        self.assertTrue(any("MISSING_REQUIRED_SCENARIO:G03-SF0013" in g for g in suite["gaps"]))


if __name__ == "__main__":
    unittest.main()
