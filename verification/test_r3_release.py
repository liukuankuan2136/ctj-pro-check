"""R3 batch-2 business release manifest tests."""
import copy
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "B"))
from analysis import release_manifest as rm


def refresh_candidate(manifest):
    """Simulate a candidate recomputing all local digests."""
    out = copy.deepcopy(manifest)
    out["manifestRole"] = "CANDIDATE"
    for comp in out["components"].values():
        comp["semanticSha256"] = rm.semantic_digest(comp.get("semantic"))
        comp["fileSha256"] = rm.sha256_bytes(rm.canonical([{k: v for k, v in e.items() if k != "semantic"} for e in comp.get("files", [])]).encode())
    body = {k: v for k, v in out.items() if k != "candidateDigest"}
    out["candidateDigest"] = rm.sha256_bytes(rm.canonical(body).encode("utf-8"))
    return out


class ReleaseManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "repo"
        for rel in ("B/assets/evcsp/business", "B/assets/contracts"):
            shutil.copytree(ROOT / rel, self.root / rel)
        self.approved = rm.build(self.root)
        self.approved["manifestRole"] = "APPROVED"

    def test_generation_deterministic_and_candidate_role(self):
        again = rm.build(self.root)
        self.assertEqual(self.approved["candidateDigest"], again["candidateDigest"])
        self.assertEqual("CANDIDATE", again["manifestRole"])
        self.assertIn("rules", again["components"])
        self.assertIn("decisionTable", again["components"])
        self.assertIn("requirements", again["components"])
        self.assertIn("knowledgeBaseline", again["components"])
        self.assertIn("approvals", again["components"])
        self.assertTrue(all(comp["fileSha256"] for comp in again["components"].values()))
        self.assertEqual(["updatedAt", "generatedAt", "manifestGeneratedAt", "runId"], again["dynamicFields"])

    def test_same_manifest_unchanged(self):
        result = rm.compare_manifests(self.approved, refresh_candidate(self.approved))
        self.assertEqual("UNCHANGED", result["status"])
        self.assertEqual("PASS", result["verdict"])
        self.assertTrue(result["approvedReusable"])
        self.assertFalse(result["requiresReview"])

    def test_semantic_digest_preserves_types_null_order_and_dynamic_fields(self):
        self.assertNotEqual(rm.semantic_digest({"a": 1}), rm.semantic_digest({"a": "1"}))
        self.assertNotEqual(rm.semantic_digest({"a": 1}), rm.semantic_digest({"a": True}))
        self.assertNotEqual(rm.semantic_digest({"a": None}), rm.semantic_digest({}))
        self.assertNotEqual(rm.semantic_digest([1, 2]), rm.semantic_digest([2, 1]))
        self.assertEqual(rm.semantic_digest({"a": 1, "updatedAt": "T1"}), rm.semantic_digest({"a": 1, "updatedAt": "T2"}))
        # Dynamic-only update changes raw digest but not semantic digest / approval reuse.
        rules_path = self.root / "B/assets/evcsp/business/rules.json"
        data = json.loads(rules_path.read_text(encoding="utf-8"))
        data["updatedAt"] = "2026-12-24T99:99:99Z"
        rules_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        candidate = rm.build(self.root)
        result = rm.compare_manifests(self.approved, refresh_candidate(candidate))
        self.assertEqual("UNCHANGED", result["status"])
        self.assertIn("rules", result["rawBytesOnlyChanges"])
        self.assertNotEqual(self.approved["components"]["rules"]["fileSha256"],
                            candidate["components"]["rules"]["fileSha256"])
        self.assertEqual(self.approved["components"]["rules"]["semanticSha256"],
                         candidate["components"]["rules"]["semanticSha256"])

    def mutate_component(self, name, mutate):
        candidate = refresh_candidate(self.approved)
        comp = candidate["components"][name]
        mutate(comp["semantic"])
        comp["semanticSha256"] = rm.semantic_digest(comp["semantic"])
        comp["files"][0]["semanticSha256"] = comp["semanticSha256"]
        comp["files"][0]["semantic"] = comp["semantic"]
        return refresh_candidate(candidate)

    def test_change_categories(self):
        cases = [
            ("rules", lambda s: s["rules"][0].__setitem__("name", "changed text"), "text"),
            ("rules", lambda s: s["rules"][0].__setitem__("expected", "changed business expectation"), "businessExpectation"),
            ("rules", lambda s: s["rules"][0].__setitem__("exceptions", "changed exception"), "exception"),
            ("rules", lambda s: s["rules"][0].__setitem__("automation", "NONE" if s["rules"][0].get("automation") != "NONE" else "IMPLEMENTED"), "checker"),
            ("rules", lambda s: s["rules"][0].__setitem__("confirmation", "PENDING" if s["rules"][0].get("confirmation") != "PENDING" else "CONFIRMED"), "confirmation"),
            ("requirements", lambda s: s["G03-SF0001"]["upload-1"]["assert"].append("new-assertion"), "assertion"),
            ("decisionTable", lambda s: s["rows"][0].__setitem__("channel", "COLLECT"), "channel"),
            ("scenarios", lambda s: s["cases"][0].__setitem__("uploadType", 99), "channel"),
        ]
        for component, mutate, expected in cases:
            candidate = self.mutate_component(component, mutate)
            result = rm.compare_manifests(self.approved, candidate)
            self.assertEqual("CHANGED", result["status"], component)
            self.assertFalse(result["approvedReusable"])
            self.assertTrue(result["requiresReview"])
            self.assertIn(expected, result["changeCategories"], (component, result["changeCategories"]))
            self.assertTrue(any(expected in c["categories"] for c in result["changes"]), component)

    def test_rule_change_with_recomputed_candidate_cannot_reuse_old_approval(self):
        candidate = self.mutate_component("rules", lambda s: s["rules"][0].__setitem__("expected", "candidate changed"))
        result = rm.compare_manifests(self.approved, candidate)
        self.assertEqual("CHANGED", result["status"])
        self.assertFalse(result["approvedReusable"])
        self.assertTrue(result["approvalReuseDetected"])
        self.assertTrue(result["approvalsNotUpdatedForRules"])
        self.assertIn("APPROVAL_NOT_UPDATED_FOR_CHANGED_RULES", result["reviewReasons"])
        self.assertTrue(result["changedRuleIds"])
        self.assertTrue(set(result["approvalsNotUpdatedForRules"]) <= set(result["changedRuleIds"]))
        self.assertNotEqual(self.approved["candidateDigest"], candidate["candidateDigest"])
        self.assertEqual("external-approved-manifest", result["trustedReference"])

    def test_approval_update_clears_reuse_flag_but_keeps_review(self):
        candidate = self.mutate_component("rules", lambda s: s["rules"][0].__setitem__("expected", "candidate changed"))
        # Mark an approval record for the changed rule as updated.
        rule_id = candidate["components"]["rules"]["semantic"]["rules"][0]["id"]
        approvals = candidate["components"]["approvals"]["semantic"]["records"]
        target = next((r for r in approvals if r.get("rule") == rule_id), None)
        if target is None:
            approvals.append({"rule": rule_id, "decision": "REVISE", "revision": 99, "author": "reviewer",
                              "time": "2026-12-24T00:00:00Z", "expected": "changed", "basis": "reviewed"})
        else:
            target["decision"] = "REVISE"
            target["revision"] = int(target.get("revision", 0)) + 1
        approvals = [r for r in approvals]
        candidate["components"]["approvals"]["semantic"]["records"] = approvals
        candidate["components"]["approvals"]["semanticSha256"] = rm.semantic_digest(candidate["components"]["approvals"]["semantic"])
        candidate["components"]["approvals"]["files"][0]["semantic"] = candidate["components"]["approvals"]["semantic"]
        candidate = refresh_candidate(candidate)
        result = rm.compare_manifests(self.approved, candidate)
        self.assertIn("confirmation", result["changeCategories"])
        self.assertFalse(result["approvalReuseDetected"])
        self.assertEqual("CHANGED", result["status"])

    def test_cli_generates_candidate_only_and_compare_is_read_only(self):
        with tempfile.TemporaryDirectory() as name:
            temp = Path(name)
            candidate_path = temp / "candidate.json"
            original = candidate_path.write_text if False else None
            rc = rm.main(["generate-candidate", "--root", str(self.root), "--output", str(candidate_path)])
            self.assertEqual(0, rc)
            before = candidate_path.read_bytes()
            approved_path = temp / "approved.json"
            approved_path.write_text(json.dumps(self.approved, ensure_ascii=False), encoding="utf-8")
            out = temp / "compare.json"
            rc = rm.main(["compare", "--approved", str(approved_path), "--candidate", str(candidate_path),
                          "--output", str(out)])
            self.assertEqual(0, rc)
            result = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual("UNCHANGED", result["status"])
            self.assertEqual(before, candidate_path.read_bytes())
            self.assertEqual("APPROVED", json.loads(approved_path.read_text(encoding="utf-8"))["manifestRole"])


if __name__ == "__main__":
    unittest.main()
