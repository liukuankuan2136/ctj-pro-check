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
        self.assertTrue(evidence["notRealBusinessAcceptance"])
        self.assertEqual(9, len(evidence["results"]))
        self.assertTrue(evidence["runId"])
        self.assertTrue(any("REAL_ENV_NOT_RUN" in gap for gap in evidence["gaps"]))
        # Pre/post readback snapshots and assertions are present.
        delete_case = next(r for r in evidence["results"] if r["scenarioId"] == "G03-SF0013")
        before_update = next(s for s in delete_case["steps"] if s["id"] == "snapshot-after-update")
        after = next(s for s in delete_case["steps"] if s["id"] == "snapshot-after-delete")
        self.assertEqual(before_update["readbackSha256"], after["readbackSha256"])
        self.assertEqual(0, after["readbackData"][0]["isDeleted"])
        self.assertEqual(1, after["readbackData"][0]["entryStatus"])

    def test_failure_reported_but_data_deleted_blocks(self):
        mock = g03_gate.MockEvcsp(faults={"report_fail_but_delete": True})
        evidence = g03_gate.run_g03(mock=mock)
        self.assertEqual("BLOCK", evidence["status"])
        blocked = [r["scenarioId"] for r in evidence["results"] if r["status"] == "BLOCK"]
        self.assertIn("G03-SF0013", blocked)
        self.assertIn("G03-SF0014", blocked)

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
        # Remove the required delete-text assertion from the scenario definition
        scenario = copy.deepcopy(scenario)
        delete = next(s for s in scenario["steps"] if s["id"] == "delete")
        delete["assert"] = [a for a in delete["assert"] if a.get("id") != "delete-text"]
        result = scenario_runner.ScenarioRunner(send=g03_gate.MockEvcsp().send,
                                                readback=g03_gate.MockEvcsp().readback).run(
            scenario, "http://simulated.local", g03_gate.DEFAULT_CONTEXT,
            requirements=requirements["G03-SF0013"])
        self.assertEqual("INCOMPLETE", result["status"])
        self.assertEqual("REQUIRED_ASSERTION_MISSING", result["reason"])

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
