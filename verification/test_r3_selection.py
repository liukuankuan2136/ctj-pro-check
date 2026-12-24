"""R3 batch-4 merged source/call-graph/knowledge/release selection tests."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "B"))
from analysis import change_selection, knowledge_baseline


class SelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline = json.loads((ROOT / "B/assets/evcsp/business/g03-knowledge-baseline.json").read_text(encoding="utf-8"))
        cls.methods = {m["signature"].split("(")[0]: m for f in cls.baseline["files"] for m in f["methods"]}

    def signature(self, prefix):
        return next(sig for sig in self.methods if sig.startswith(prefix))

    def test_channel_collect_detail_and_common_method_chains(self):
        targets = [
            self.signature("VoucherBizApiServiceImpl#deleteVoucher"),
            self.signature("VoucherBizApiServiceImpl#deleteEvoucherCollect"),
            self.signature("VoucherBizApiServiceImpl#deleteDetail"),
        ]
        changed = [{"signature": sig, "reason": "METHOD_DIGEST_CHANGED", "path": "VoucherBizApiServiceImpl.java"}
                   for sig in targets]
        result = change_selection.select(changed_methods=changed, artifacts_present=True)
        self.assertEqual("SELECTED", result["status"])
        self.assertTrue(result["staticAssociationOnly"])
        self.assertTrue(result["requiresExecutionEvidence"])
        selected = result["selected"]
        rules = {row["rule"] for row in selected}
        self.assertIn("STATE-008", rules)
        self.assertIn("STATE-007", rules)
        gates = {row["gate"] for row in selected}
        self.assertEqual({"G03"}, gates)
        for row in selected:
            self.assertFalse(row["executionEvidence"])
            self.assertEqual("REQUIRES_EXECUTION_EVIDENCE", row["verdictHint"])
            self.assertTrue(row["reasons"])
        collect_rows = [row for row in selected if row["scenario"] in {"G03-CH04", "G03-CH05", "G03-CH06", "G03-CH07", "G03-CH08", "G03-COLLECT-MIXED"}]
        self.assertTrue(collect_rows)
        self.assertTrue(any(row["annotation"] and row["annotation"].get("simulationOnly") for row in collect_rows))
        self.assertTrue(result["collectSimulationAnnotations"])
        # Reasons are preserved and deduped per selection key.
        self.assertTrue(all(len(row["reasons"]) == len(set(row["reasons"])) for row in selected))

    def test_source_alert_zero_but_call_graph_hit_still_selects(self):
        sig = self.signature("VoucherBizApiServiceImpl#deleteEvoucherByVouIds")
        graph_paths = [{"id": "entry", "path": ["com.ctjsoft.evasp.external.voucher.controller.EVoucherController#queryFileByVouId", "com.ctjsoft.evasp.evoucher.service.impl.VoucherBizApiServiceImpl." + sig]},
                       {"path": "com.ctjsoft.evasp.evoucher.service.impl.VoucherBizApiServiceImpl.deleteEvoucherCollect(String,List<VoucherInfo>)"}]
        result = change_selection.select(source_alerts=[], graph_paths=graph_paths)
        self.assertEqual("SELECTED", result["status"])
        reasons = [r for row in result["selected"] for r in row["reasons"]]
        self.assertTrue(any("CALL_GRAPH_HIT" in r for r in reasons), reasons)
        self.assertIn("STATE-007", {row["rule"] for row in result["selected"]})
        self.assertNotIn("MISSING_ARTIFACT", result["gaps"])

    def test_missing_artifact_unmapped_and_no_executor_gaps_reported(self):
        result = change_selection.select(changed_methods=[{"signature": self.signature("VoucherBizApiServiceImpl#deleteVoucher"),
                                                            "reason": "METHOD_DIGEST_CHANGED"}], artifacts_present=False)
        self.assertIn("MISSING_ARTIFACT", result["gaps"])
        unmapped = change_selection.select(changed_methods=[{"signature": "UnknownService#missing()", "reason": "METHOD_DIGEST_CHANGED"}],
                                           artifacts_present=True)
        self.assertIn("NO_MAPPING:UnknownService#missing()", unmapped["gaps"])
        self.assertEqual("INCOMPLETE", unmapped["status"])
        # A gate without a registered executor is reported, not silently executed.
        temp_gates = ROOT / ".procheck-r3-test-gates.json"
        try:
            original = json.loads((ROOT / "B/assets/evcsp/business/gates.json").read_text(encoding="utf-8"))
            original["gates"][0]["rules"] = ["STATE-007"]
            # map a baseline method to a synthetic gate through a temporary baseline copy
            baseline = json.loads((ROOT / "B/assets/evcsp/business/g03-knowledge-baseline.json").read_text(encoding="utf-8"))
            sig = self.signature("VoucherBizApiServiceImpl#deleteVoucher")
            full_sig = sig
            for f in baseline["files"]:
                for m in f["methods"]:
                    if m["signature"].rsplit("(", 1)[0] == sig:
                        full_sig = m["signature"]
                        m["bindings"] = {"rules": ["STATE-007"], "interfaces": ["F004"], "gates": ["G01"], "scenarios": ["SF0001"]}
            temp_base = ROOT / ".procheck-r3-test-baseline.json"
            temp_base.write_text(json.dumps(baseline, ensure_ascii=False), encoding="utf-8")
            try:
                no_exec = change_selection.select(baseline_path=temp_base, changed_methods=[
                    {"signature": full_sig, "reason": "METHOD_DIGEST_CHANGED"}], artifacts_present=True)
                self.assertTrue(any(g.startswith("NO_EXECUTOR:G01") for g in no_exec["gaps"]), no_exec["gaps"])
            finally:
                temp_base.unlink(missing_ok=True)
        finally:
            temp_gates.unlink(missing_ok=True)

    def test_simulated_matrix_counts_current_external_and_collect_ranges(self):
        result = change_selection.select(changed_methods=[{"signature": self.signature("VoucherBizApiServiceImpl#deleteEvoucherCollect"),
                                                           "reason": "METHOD_DIGEST_CHANGED"}], artifacts_present=True)
        annotations = result["collectSimulationAnnotations"]
        self.assertTrue(any(a.get("scenario") == "CH06" for a in annotations))
        self.assertTrue(all(a["externalReachable"] is False for a in annotations))


if __name__ == "__main__":
    unittest.main()
