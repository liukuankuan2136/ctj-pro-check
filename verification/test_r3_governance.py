"""R3 batch-1 governance/layering/guard tests."""
import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "B"))
sys.path.insert(0, str(ROOT / "verification"))


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BoundariesTests(unittest.TestCase):
    def test_boundaries_exit_zero(self):
        result = subprocess.run([sys.executable, "-I", str(ROOT / "verification/boundaries.py")],
                                cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual({"violations": []}, json.loads(result.stdout))

    def test_injected_identifier_and_contract_filename_fail(self):
        boundaries = load_module("r3_boundaries", ROOT / "verification/boundaries.py")
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            saved = boundaries.ROOT
            try:
                boundaries.ROOT = root
                (root / "B/assets/evcsp").mkdir(parents=True)
                (root / "B/assets/evcsp/impact.json").write_text(json.dumps({
                    "repositoryId": "sample-repo", "entries": {"sample.api": "example.Entry:method"},
                    "alertRules": {"SAMPLE-01": "sample.api"}, "requiredRules": []}), encoding="utf-8")
                (root / "B/assets/contracts").mkdir(parents=True)
                (root / "B/assets/contracts/index.txt").write_text("sample.yml\n", encoding="utf-8")
                (root / "B/assets/contracts/sample.yml").write_text("version: 1\n", encoding="utf-8")
                (root / "B/review-engine").mkdir(parents=True)
                (root / "C/governance").mkdir(parents=True)
                (root / "C/cloud/app/src/main/java/com/procheck/cloud").mkdir(parents=True)
                self.assertEqual([], list(boundaries.violations()))
                (root / "C/governance/bad.py").write_text('X = "sample-repo"\n', encoding="utf-8")
                (root / "C/cloud/app/src/main/java/com/procheck/cloud/Bad.java").write_text(
                    'class Bad { String x = "sample.yml"; }\n', encoding="utf-8")
                errors = list(boundaries.violations())
                self.assertTrue(any("bad.py" in e for e in errors), errors)
                self.assertTrue(any("Bad.java" in e for e in errors), errors)
            finally:
                boundaries.ROOT = saved


class AdapterConfigTests(unittest.TestCase):
    def test_second_config_has_no_voucher_business_identifier(self):
        import re
        base = ROOT / "B/assets/evcsp"
        example_files = [base / "gate-review.example.json", base / "gate-review-example-proposals.json",
                         base / "acceptance-adapter.example.json"]
        forbidden = re.compile(r"evasp|evcsp|voucher|download-by-id", re.I)
        for path in example_files:
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(forbidden.search(text), f"{path}: sample config contains business identifier")
            json.loads(text)
        example = json.loads((base / "gate-review.example.json").read_text(encoding="utf-8"))
        self.assertEqual("sample.user.query", example["reportReview"]["interfaceIds"][0])
        self.assertEqual("profile", example["reportReview"]["requiredCapabilities"][0])
        adapter = json.loads((base / "acceptance-adapter.example.json").read_text(encoding="utf-8"))
        self.assertIn("sample-service", adapter["repositories"])
        self.assertEqual("knowledge_baseline", adapter["repositories"]["sample-service"]["sourceChecks"][0]["checker"])

    def test_gate_review_config_contains_required_metadata_and_history(self):
        base = ROOT / "B/assets/evcsp"
        config = json.loads((base / "gate-review.json").read_text(encoding="utf-8"))
        resource, = config["candidateResources"]
        self.assertEqual("voucher-proposals.json", resource["resource"])
        self.assertEqual("voucher-proposals-v1", resource["reportId"])
        self.assertEqual(["download", "detail", "batch"], resource["requiredCapabilities"])
        self.assertEqual(["ADOPT", "REVISE", "SKIP", "PENDING"], resource["decisions"])
        self.assertEqual(["KEEP", "ALLOW", "PENDING"], config["reportReview"]["decisions"])
        self.assertTrue(config["history"]["mappings"])
        source = (ROOT / "C/cloud/app/src/main/java/com/procheck/cloud/GateReviews.java").read_text(encoding="utf-8")
        for hardcoded in ("voucher-proposals.json", "voucher-proposals-v1", "evasp.voucher.download-by-id"):
            self.assertNotIn(hardcoded, source)

    def test_accept_source_check_dispatch_and_gaps(self):
        accept = load_module("r3_accept", ROOT / "C/governance/accept.py")
        with tempfile.TemporaryDirectory() as name:
            temp = Path(name)
            adapter = temp / "adapter.json"
            result_report = {"gaps": []}
            calls = []
            original_registry = dict(accept.CHECKER_REGISTRY)
            old_env = os.environ.get("PC_PRODUCT_GIT")
            try:
                def fake_checker(policy, repo, base, head, interface_id, check):
                    calls.append((str(policy), str(repo), base, head, interface_id, check["checker"]))
                    return {"status": "PASS", "checks": {"endpoint": {"status": "PASS"}}}

                accept.CHECKER_REGISTRY["source_gate"] = fake_checker
                os.environ["PC_PRODUCT_GIT"] = str(temp)
                adapter.write_text(json.dumps({"version": 1, "repositories": {"sample-repo": {"sourceChecks": [
                    {"interfaceId": "sample.api", "checker": "source_gate", "bundleVersion": 2,
                     "requiresProductGit": True, "resultKey": "source"}]}}}), encoding="utf-8")
                args = SimpleNamespace(policy=temp / "policy.json", adapter=adapter)
                accept.run_source_checks(args, {"bundleVersion": 2}, {"sample.api": {}}, result_report,
                                         {"repositoryId": "sample-repo"})
                self.assertEqual(1, len(calls))
                self.assertEqual("sample.api", calls[0][4])
                self.assertEqual("PASS", result_report["source"]["status"])
                self.assertEqual([], result_report["gaps"])
                # missing product git is an explicit gap
                del os.environ["PC_PRODUCT_GIT"]
                report2 = {"gaps": []}
                accept.run_source_checks(args, {"bundleVersion": 2}, {"sample.api": {}}, report2,
                                         {"repositoryId": "sample-repo"})
                self.assertIn("MISSING_PRODUCT_GIT", report2["gaps"])
                # unknown checker is an explicit gap, never silently skipped
                adapter.write_text(json.dumps({"version": 1, "repositories": {"sample-repo": {"sourceChecks": [
                    {"interfaceId": "sample.api", "checker": "os.system", "bundleVersion": 2}]}}}), encoding="utf-8")
                report3 = {"gaps": []}
                accept.run_source_checks(args, {"bundleVersion": 2}, {"sample.api": {}}, report3,
                                         {"repositoryId": "sample-repo"})
                self.assertIn("UNKNOWN_CHECKER_OS_SYSTEM", report3["gaps"])
                # missing adapter is an explicit gap
                args_bad = SimpleNamespace(policy=temp / "policy.json", adapter=temp / "missing.json")
                report4 = {"gaps": []}
                accept.run_source_checks(args_bad, {"bundleVersion": 2}, {"sample.api": {}}, report4,
                                         {"repositoryId": "sample-repo"})
                self.assertIn("MISSING_ACCEPTANCE_ADAPTER", report4["gaps"])
            finally:
                accept.CHECKER_REGISTRY.clear()
                accept.CHECKER_REGISTRY.update(original_registry)
                if old_env is None:
                    os.environ.pop("PC_PRODUCT_GIT", None)
                else:
                    os.environ["PC_PRODUCT_GIT"] = old_env


class GuardTests(unittest.TestCase):
    def test_before_after_execution_guard_and_ci_artifacts(self):
        guard = load_module("r3_guard_context", ROOT / "verification/guard.py")
        with tempfile.TemporaryDirectory() as name:
            temp = Path(name)
            approved, work = temp / "approved", temp / "trusted-work"
            self.build(approved)
            shutil.copytree(approved, work)
            before = guard.compare(approved, work)
            self.assertFalse(any(before.values()))
            (work / "C/executor.py").write_text("mutated during execution", encoding="utf-8")
            after = guard.compare(approved, work)
            self.assertEqual(["C/executor.py"], after["changed"])
            self.assertEqual("C/executor.py", after["changed"][0])
        ci = (ROOT / "verification/gitlab-ci.yml").read_text(encoding="utf-8")
        for required in ("when: always", "guard-diff.json", "integrity.json", "summary.json",
                         "guard-coverage.json", "g03-evidence.json", "g03-manifest.json",
                         "evidence-review.json", "verdict.json", "PENDING_APPROVAL",
                         "test_business_toolkit.py", "test_business_regressions.py",
                         "test_g03_gate.py", "test_g03_r2.py", "test_g03_r2_neg.py",
                         "test_r3_governance.py", "test_r3_knowledge.py", "test_r3_release.py",
                         "test_r3_evidence.py", "test_r3_selection.py"):
            self.assertIn(required, ci)
        self.assertGreaterEqual(ci.count("when: always"), 2)

    def build(self, root):
        for folder in ("B/demo", "C/cloud", "verification", "docs/04-参考资料/规范来源/p3c-1.7.0"):
            (root / folder).mkdir(parents=True, exist_ok=True)
        (root / "pom.xml").write_text("pom-approved", encoding="utf-8")
        (root / "B/policy.json").write_text("{}", encoding="utf-8")
        (root / "C/executor.py").write_text("executor-code", encoding="utf-8")
        (root / "verification/guard.py").write_text("guard-code", encoding="utf-8")

    def test_guard_same_add_remove_change_missing_link_cache(self):
        guard = load_module("r3_guard", ROOT / "verification/guard.py")
        with tempfile.TemporaryDirectory() as name:
            temp = Path(name)
            approved, candidate = temp / "approved", temp / "candidate"
            self.build(approved)
            shutil.copytree(approved, candidate)
            self.assertEqual({}, {k: v for k, v in guard.compare(approved, candidate).items() if v})
            with self.assertRaises(ValueError):
                guard.compare(approved, approved)
            (candidate / "C/executor.py").write_text("changed", encoding="utf-8")
            (candidate / "verification/guard.py").write_text("changed-guard", encoding="utf-8")
            (candidate / "B/assertion.py").write_text("new-assertion", encoding="utf-8")
            (candidate / "B/policy.json").unlink()
            delta = guard.compare(approved, candidate)
            self.assertEqual(["B/assertion.py"], delta["added"])
            self.assertEqual(["B/policy.json"], delta["removed"])
            self.assertIn("C/executor.py", delta["changed"])
            self.assertIn("verification/guard.py", delta["changed"])
            # Missing root file in candidate is reported as removed, not a crash.
            (candidate / "pom.xml").unlink()
            self.assertIn("pom.xml", guard.compare(approved, candidate)["removed"])
            # Cache/run exclusions: target, __pycache__, demo temp dirs
            (candidate / "C/__pycache__").mkdir()
            (candidate / "C/__pycache__/x.pyc").write_bytes(b"cache")
            (candidate / "C/target").mkdir()
            (candidate / "C/target/generated").write_text("build", encoding="utf-8")
            (candidate / "B/demo/.work").mkdir()
            (candidate / "B/demo/.work/tmp").write_text("run", encoding="utf-8")
            self.assertNotIn("C/__pycache__/x.pyc", guard.compare(approved, candidate)["added"])
            self.assertNotIn("C/target/generated", guard.compare(approved, candidate)["added"])
            self.assertNotIn("B/demo/.work/tmp", guard.compare(approved, candidate)["added"])
            # Symlinks are rejected, not followed.
            link = candidate / "C/link"
            os.symlink(candidate / "C/executor.py", link)
            with self.assertRaises(ValueError):
                guard.compare(approved, candidate)
            link.unlink()
            # Guard coverage documents protected scopes and exclusions.
            coverage = guard.coverage()
            self.assertIn("B", coverage["included"])
            self.assertIn("C", coverage["included"])
            self.assertIn("verification", coverage["included"])
            self.assertIn("**/target", coverage["exclusions"])


if __name__ == "__main__":
    unittest.main()
