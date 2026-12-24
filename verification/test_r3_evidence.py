"""R3 batch-3 execution version binding and generic C evidence review tests."""
import copy
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "B"))
from analysis import g03_gate


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def evidence_bytes(doc):
    return (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


class EvidenceBindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence = g03_gate.run_g03()
        cls.raw = evidence_bytes(cls.evidence)
        cls.sha = hashlib.sha256(cls.raw).hexdigest()
        cls.manifest = g03_gate.build_manifest(cls.evidence, cls.sha)
        cls.plan = json.loads((ROOT / "B/assets/evcsp/business/g03-evidence-plan.json").read_text(encoding="utf-8"))
        cls.real_plan = json.loads((ROOT / "B/assets/evcsp/business/g03-evidence-plan-real.json").read_text(encoding="utf-8"))
        cls.review_mod = load_module("r3_evidence_review", ROOT / "C/governance/evidence_review.py")

    def review(self, evidence=None, *, plan=None, manifest=None, sha=None, run_id=None):
        ev = self.evidence if evidence is None else evidence
        return self.review_mod.review(plan or self.plan, ev, manifest=self.manifest if manifest is None else manifest,
                                      trusted_run_id=ev.get("runId") if run_id is None else run_id,
                                      evidence_sha256=self.sha if sha is None else sha)

    def test_evidence_execution_binding_and_reports(self):
        ev = self.evidence
        self.assertEqual("PASS", ev["status"])
        self.assertEqual(21, len(ev["results"]))
        self.assertEqual("SIMULATED_MOCK", ev["evidenceKind"])
        execution = ev["execution"]
        self.assertEqual(ev["runId"], execution["runId"])
        self.assertEqual("G03", execution["gateId"])
        self.assertTrue(execution["releaseVersion"])
        self.assertTrue(execution["inputsDigest"])
        self.assertTrue(execution["executor"]["executorDigest"])
        self.assertEqual(3, len(execution["executor"]["files"]))
        self.assertFalse(execution["artifact"]["applicable"])
        self.assertTrue(execution["environment"]["mockOnly"])
        self.assertFalse(execution["environment"]["real"])
        for result in ev["results"]:
            self.assertIn("STATE-008", result["resolvedRules"])
            self.assertTrue(result["resolvedRules"])
        self.assertIn("STATE-008", ev["ruleVersions"])
        self.assertNotEqual("draft-2026-12-24", ev["ruleVersions"]["STATE-008"].get("version"))
        self.assertTrue(ev["ruleVersions"]["STATE-008"]["ruleDigest"])
        self.assertEqual("PASS", ev["report"]["toolSimulation"]["status"])
        self.assertEqual("NOT_VERIFIED", ev["report"]["productAcceptance"]["status"])
        self.assertEqual(21, len(ev["report"]["businessCoverage"]["implementedScenarios"]))
        self.assertIn("G03-CH06", ev["report"]["businessCoverage"]["simulatedOnlyCases"])
        self.assertEqual(5, len(ev["gaps"]))
        self.assertFalse(ev["channelSimulation"]["simulationPathsAreProductEntries"])
        # Important assertion IDs and readback identity are present in step evidence.
        c06 = next(r for r in ev["results"] if r["scenarioId"] == "G03-CH06")
        before = next(s for s in c06["steps"] if s["id"] == "snapshot-before")
        self.assertIn("before-userId", before["readbackAssertionIds"])
        self.assertEqual("id_set", before["readbackIdentity"]["mode"])

    def test_positive_review_passes_only_from_step_evidence(self):
        result = self.review()
        self.assertEqual("PASS", result["verdict"], result)
        self.assertEqual([], result["gaps"])
        self.assertEqual(21, result["checkedScenarios"])
        self.assertTrue(result["checkedSteps"] > 50)
        self.assertTrue(result["checkedAssertions"] > 100)

    def test_top_level_pass_with_missing_scenario_or_step_incomplete(self):
        ev = copy.deepcopy(self.evidence)
        ev["results"] = ev["results"][:-1]
        self.assertEqual("INCOMPLETE", self.review(ev)["verdict"])
        ev2 = copy.deepcopy(self.evidence)
        ev2["results"][0]["steps"] = [s for s in ev2["results"][0]["steps"] if s["id"] != "delete"]
        result = self.review(ev2)
        self.assertEqual("INCOMPLETE", result["verdict"])
        self.assertTrue(any("MISSING_REQUIRED_STEP" in g for g in result["gaps"]), result)

    def test_missing_assertion_or_readback_identity_evidence_incomplete(self):
        ev = copy.deepcopy(self.evidence)
        upload = next(s for s in ev["results"][0]["steps"] if s["id"] == "upload-1")
        upload["assertionIds"] = [a for a in upload["assertionIds"] if a != "upload-code"]
        self.assertTrue(any("MISSING_REQUIRED_ASSERTION" in g for g in self.review(ev)["gaps"]))
        ev2 = copy.deepcopy(self.evidence)
        before = next(s for s in ev2["results"][0]["steps"] if s["id"] == "snapshot-before")
        before["readbackIdentity"]["actualIds"] = ["OTHER"]
        self.assertTrue(any("READBACK_IDENTITY_SET_MISMATCH" in g for g in self.review(ev2)["gaps"]))
        ev3 = copy.deepcopy(self.evidence)
        before3 = next(s for s in ev3["results"][0]["steps"] if s["id"] == "snapshot-before")
        before3["readbackIdentity"]["result"] = "MISMATCH"
        self.assertTrue(any("READBACK_IDENTITY_NOT_PASS" in g for g in self.review(ev3)["gaps"]))
        ev4 = copy.deepcopy(self.evidence)
        before4 = next(s for s in ev4["results"][0]["steps"] if s["id"] == "snapshot-before")
        del before4["readbackIdentity"]
        self.assertTrue(any("MISSING_READBACK_IDENTITY" in g for g in self.review(ev4)["gaps"]))

    def test_business_block_versus_missing_evidence(self):
        ev = copy.deepcopy(self.evidence)
        delete = next(s for s in ev["results"][0]["steps"] if s["id"] == "delete")
        delete["status"] = "BLOCK"
        delete["failed"] = ["delete-code:jsonEquals:$.code"]
        result = self.review(ev)
        self.assertEqual("BLOCK", result["verdict"])
        self.assertTrue(result["businessFailure"])
        self.assertTrue(result["blockReasons"])
        ev2 = copy.deepcopy(self.evidence)
        ev2["results"].append(copy.deepcopy(ev2["results"][0]))
        result2 = self.review(ev2)
        self.assertEqual("INCOMPLETE", result2["verdict"])
        self.assertFalse(result2["businessFailure"])
        self.assertTrue(any("DUPLICATE_SCENARIO" in g for g in result2["gaps"]))

    def test_stale_cross_run_tampered_evidence_rejected(self):
        result = self.review(run_id="run-other")
        self.assertIn("STALE_EVIDENCE", result["gaps"])
        self.assertEqual("INCOMPLETE", result["verdict"])
        bad_manifest = copy.deepcopy(self.manifest)
        bad_manifest["runId"] = "run-other"
        result2 = self.review(manifest=bad_manifest)
        self.assertIn("CROSS_RUN_REUSE", result2["gaps"])
        result3 = self.review(sha="0" * 64)
        self.assertIn("EVIDENCE_DIGEST_MISMATCH", result3["gaps"])
        ev = copy.deepcopy(self.evidence)
        ev["execution"]["inputsDigest"] = "f" * 64
        result4 = self.review(ev)
        self.assertTrue(any("EXECUTION_MISMATCH_INPUTSDIGEST" in g for g in result4["gaps"]))
        ev2 = copy.deepcopy(self.evidence)
        ev2["execution"]["executor"]["executorDigest"] = "e" * 64
        result5 = self.review(ev2)
        self.assertIn("EXECUTOR_VERSION_MISMATCH", result5["gaps"])
        ev3 = copy.deepcopy(self.evidence)
        ev3["execution"]["releaseVersion"] = "old-release"
        self.assertTrue(any("EXECUTION_MISMATCH_RELEASEVERSION" in g for g in self.review(ev3)["gaps"]))

    def test_replaced_rules_executor_sample_or_manifest_inputs_rejected(self):
        bad_manifest = copy.deepcopy(self.manifest)
        bad_manifest["decisionTable"] = {"sha256": "0" * 64}
        result = self.review(manifest=bad_manifest)
        self.assertIn("MANIFEST_INPUT_MISMATCH_DECISIONTABLE", result["gaps"])
        bad_manifest2 = copy.deepcopy(self.manifest)
        bad_manifest2["rulesAsset"] = {"sha256": "0" * 64}
        self.assertIn("MANIFEST_INPUT_MISMATCH_RULESASSET", self.review(manifest=bad_manifest2)["gaps"])
        bad_manifest3 = copy.deepcopy(self.manifest)
        bad_manifest3["executor"]["executorDigest"] = "0" * 64
        self.assertIn("MANIFEST_EXECUTOR_MISMATCH", self.review(manifest=bad_manifest3)["gaps"])
        ev = copy.deepcopy(self.evidence)
        ev["execution"]["sampleVersion"] = "0" * 64
        self.assertTrue(any("EXECUTION_MISMATCH_SAMPLEVERSION" in g for g in self.review(ev)["gaps"]))
        ev2 = copy.deepcopy(self.evidence)
        ev2["execution"]["inputs"]["rules.json"] = "0" * 64
        self.assertTrue(any("MANIFEST_INPUT_MISMATCH_RULESASSET" in g for g in self.review(ev2)["gaps"]))

    def test_simulated_cannot_masquerade_as_real_or_satisfy_real_plan(self):
        ev = copy.deepcopy(self.evidence)
        ev["execution"]["environment"]["real"] = True
        result = self.review(ev)
        self.assertIn("SIMULATED_MISREPRESENTED_AS_REAL", result["gaps"])
        ev2 = copy.deepcopy(self.evidence)
        ev2["evidenceKind"] = "REAL_API_DB"
        ev2["execution"]["environment"]["real"] = True
        ev2["execution"]["environment"]["mockOnly"] = False
        result2 = self.review(ev2)
        self.assertIn("SIMULATED_MISREPRESENTED_AS_REAL", result2["gaps"])
        # A protected real-evidence plan must not pass on simulated evidence.
        real_result = self.review(plan=self.real_plan)
        self.assertEqual("INCOMPLETE", real_result["verdict"])
        self.assertIn("REAL_EVIDENCE_REQUIRED", real_result["gaps"])
        unexpected = copy.deepcopy(self.evidence)
        unexpected["gaps"].append("SOMETHING_NEW: failed")
        self.assertTrue(any("UNEXPECTED_EVIDENCE_GAP" in g for g in self.review(unexpected)["gaps"]))

    def test_cli_and_untrusted_manifest(self):
        with tempfile.TemporaryDirectory() as name:
            temp = Path(name)
            ev_path, man_path, plan_path = temp / "ev.json", temp / "manifest.json", temp / "plan.json"
            ev_path.write_bytes(self.raw)
            man_path.write_text(json.dumps(self.manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            plan_path.write_text(json.dumps(self.plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            man_sha = hashlib.sha256(man_path.read_bytes()).hexdigest()
            cmd = [sys.executable, str(ROOT / "C/governance/evidence_review.py"), "--plan", str(plan_path),
                   "--evidence", str(ev_path), "--manifest", str(man_path), "--manifest-sha256", man_sha,
                   "--run-id", self.evidence["runId"]]
            ok = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            self.assertEqual(0, ok.returncode, ok.stdout + ok.stderr)
            self.assertEqual("PASS", json.loads(ok.stdout)["verdict"])
            bad = subprocess.run(cmd[:-1] + ["run-other"], capture_output=True, text=True, timeout=60)
            self.assertEqual(2, bad.returncode)
            self.assertIn("STALE_EVIDENCE", bad.stdout)
            # Tampered evidence bytes no longer match manifest.
            ev_path.write_bytes(self.raw + b" ")
            tampered = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            self.assertEqual(2, tampered.returncode)
            self.assertIn("EVIDENCE_DIGEST_MISMATCH", tampered.stdout)
            # Untrusted manifest digest.
            untrusted = subprocess.run([sys.executable, str(ROOT / "C/governance/evidence_review.py"),
                                        "--plan", str(plan_path), "--evidence", str(ev_path),
                                        "--manifest", str(man_path), "--manifest-sha256", "0" * 64,
                                        "--run-id", self.evidence["runId"]], capture_output=True, text=True, timeout=60)
            self.assertEqual(2, untrusted.returncode)
            self.assertIn("UNTRUSTED_MANIFEST", untrusted.stdout)


if __name__ == "__main__":
    unittest.main()
