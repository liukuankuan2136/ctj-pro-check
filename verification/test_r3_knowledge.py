"""R3 batch-2 source knowledge baseline generation/comparison tests."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "B"))
from analysis import knowledge_baseline as kb

JAVA_MAIN = """package sample;
public class DemoService {
    public int delete(String id) { return helper(id); }
    private int helper(String id) { return id.length(); }
    public int unrelated() { return 1; }
}
"""
JAVA_HELPER = """package sample;
public class Helper {
    public static int normalize(int value) { return value + 1; }
}
"""


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)


class KnowledgeBaselineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "product"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "test@example.invalid")
        git(self.repo, "config", "user.name", "test")
        (self.repo / "src").mkdir()
        (self.repo / "src/DemoService.java").write_text(JAVA_MAIN, encoding="utf-8")
        (self.repo / "src/Helper.java").write_text(JAVA_HELPER, encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "base")
        self.base = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.assets = self.root / "assets"
        self.assets.mkdir()
        (self.assets / "rules.json").write_text(json.dumps({"rules": [
            {"id": "R-DELETE", "name": "删除规则", "confirmation": "CONFIRMED", "source": "human"},
            {"id": "R-HELPER", "name": "公共依赖规则", "confirmation": "CANDIDATE", "source": "source"},
        ]}, ensure_ascii=False), encoding="utf-8")
        (self.assets / "review-history.json").write_text(json.dumps({"records": [
            {"rule": "R-DELETE", "decision": "ADOPT", "revision": 1, "time": "2026-12-24T00:00:00Z", "author": "reviewer"}
        ]}, ensure_ascii=False), encoding="utf-8")
        self.spec = self.assets / "spec.json"
        self.spec.write_text(json.dumps({
            "version": 1, "repositoryId": "sample/product", "sourceType": "PRODUCT_SOURCE",
            "gates": ["G03"], "interfaces": ["F004"], "scenarios": ["SF0001"],
            "files": [
                {"path": "src/DemoService.java", "rules": ["R-HELPER"], "methods": {
                    "delete": {"rules": ["R-DELETE"]},
                    "helper": {"rules": ["R-HELPER"]},
                    "unrelated": {"rules": ["R-DELETE"]},
                }},
                {"path": "src/Helper.java", "rules": ["R-HELPER"]},
            ],
        }, ensure_ascii=False), encoding="utf-8")
        self.baseline_path = self.root / "baseline.json"
        self.baseline = kb.generate(self.spec, self.repo, self.base)
        self.baseline_path.write_text(json.dumps(self.baseline, ensure_ascii=False, indent=2), encoding="utf-8")

    def test_generation_is_repeatable_and_binds_evidence(self):
        again = kb.generate(self.spec, self.repo, self.base)
        self.assertEqual(self.baseline["baselineDigest"], again["baselineDigest"])
        self.assertEqual(self.base, self.baseline["commit"])
        self.assertEqual("PRODUCT_SOURCE", self.baseline["sourceType"])
        demo = next(f for f in self.baseline["files"] if f["path"] == "src/DemoService.java")
        self.assertEqual("PARSED", demo["parseStatus"])
        self.assertEqual("METHOD", demo["precision"])
        self.assertRegex(demo["blob"], r"^[0-9a-f]{40}$")
        self.assertRegex(demo["sha256"], r"^[0-9a-f]{64}$")
        delete = next(m for m in demo["methods"] if m["signature"].startswith("DemoService#delete("))
        self.assertEqual(kb.ALGORITHM, delete["algorithm"])
        self.assertIn("R-DELETE", delete["bindings"]["rules"])
        self.assertIn("R-DELETE", self.baseline["ruleRevisions"])
        self.assertEqual("CONFIRMED", self.baseline["ruleRevisions"]["R-DELETE"]["confirmation"])
        self.assertTrue(self.baseline["humanRecords"]["R-DELETE"])

    def test_unchanged_and_related_common_dependency_change(self):
        same = kb.compare(self.baseline_path, self.repo, self.base, self.base)
        self.assertEqual("PASS", same["status"])
        self.assertFalse(same["businessFailure"])
        self.assertEqual(2, len(same["classifications"]["unchanged"]))
        # Modify common dependency helper method.
        text = (self.repo / "src/Helper.java").read_text(encoding="utf-8").replace("value + 1", "value + 2")
        (self.repo / "src/Helper.java").write_text(text, encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "common dependency change")
        head = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        result = kb.compare(self.baseline_path, self.repo, self.base, head)
        self.assertEqual("REVIEW", result["status"])
        self.assertFalse(result["businessFailure"])
        changed = result["classifications"]["changed"]
        self.assertEqual(1, len(changed))
        self.assertEqual("src/Helper.java", changed[0]["path"])
        methods = changed[0]["changedMethods"]
        self.assertEqual(1, len(methods))
        self.assertEqual("METHOD_DIGEST_CHANGED", methods[0]["reason"])
        self.assertIn("R-HELPER", methods[0]["bindings"]["rules"])
        self.assertIn("METHOD_DIGEST_CHANGED", result["reviewReasons"])

    def test_unrelated_method_change_does_not_select_other_rule(self):
        text = (self.repo / "src/DemoService.java").read_text(encoding="utf-8").replace("return 1;", "return 3;")
        (self.repo / "src/DemoService.java").write_text(text, encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "unrelated")
        head = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        result = kb.compare(self.baseline_path, self.repo, self.base, head)
        changed = result["classifications"]["changed"][0]["changedMethods"]
        self.assertEqual(1, len(changed))
        self.assertTrue(changed[0]["signature"].startswith("DemoService#unrelated("))
        self.assertIn("R-DELETE", changed[0]["bindings"]["rules"])
        # File-level conservative bindings may also include shared file rules; Helper methods stay unchanged.
        self.assertIn("R-HELPER", changed[0]["bindings"]["rules"])
        self.assertNotIn("Helper", json.dumps(result["classifications"]["changed"][0]["changedMethods"]))

    def test_deleted_method_and_file_classes(self):
        text = (self.repo / "src/DemoService.java").read_text(encoding="utf-8").replace(
            "    private int helper(String id) { return id.length(); }\n", "")
        (self.repo / "src/DemoService.java").write_text(text, encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "remove method")
        head = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        result = kb.compare(self.baseline_path, self.repo, self.base, head)
        removed = result["classifications"]["changed"][0]["removedMethods"]
        self.assertEqual("METHOD_REMOVED", removed[0]["reason"])
        self.assertIn("R-HELPER", removed[0]["bindings"]["rules"])

    def test_missing_renamed_unparseable_and_no_baseline(self):
        # New file without baseline entry.
        (self.repo / "src/NewFile.java").write_text("package sample;\nclass NewFile {}\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "new file")
        head1 = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        result = kb.compare(self.baseline_path, self.repo, self.base, head1)
        self.assertEqual(["src/NewFile.java"], [n["path"] for n in result["classifications"]["noBaseline"]])
        self.assertIn("NO_BASELINE_FOR_FILE", result["reviewReasons"])
        # Rename file to new directory with same basename.
        (self.repo / "moved").mkdir()
        git(self.repo, "mv", "src/Helper.java", "moved/Helper.java")
        git(self.repo, "commit", "-qm", "rename")
        head2 = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        renamed = kb.compare(self.baseline_path, self.repo, self.base, head2)["classifications"]["renamed"]
        self.assertEqual("src/Helper.java", renamed[0]["path"])
        self.assertEqual(["moved/Helper.java"], renamed[0]["renamedCandidates"])
        # Delete file entirely.
        git(self.repo, "rm", "-q", "moved/Helper.java")
        git(self.repo, "commit", "-qm", "delete")
        head3 = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        missing = kb.compare(self.baseline_path, self.repo, self.base, head3)["classifications"]
        missing_paths = {x["path"] for x in missing["missing"]}
        self.assertIn("src/Helper.java", missing_paths)
        # Unparseable Java falls back to file precision and reports precision limit.
        (self.repo / "src/DemoService.java").write_text("this is not java {{{", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "broken java")
        head4 = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        unparseable = kb.compare(self.baseline_path, self.repo, self.base, head4)["classifications"]["unparseable"]
        self.assertEqual("src/DemoService.java", unparseable[0]["path"])
        self.assertEqual("FILE", unparseable[0]["precision"])
        self.assertEqual("FILE_UNPARSEABLE", unparseable[0]["reason"])

    def test_invalid_or_missing_baseline(self):
        bad = self.root / "bad.json"
        bad.write_text("{}", encoding="utf-8")
        result = kb.compare(bad, self.repo, self.base, self.base)
        self.assertEqual("INCOMPLETE", result["status"])
        self.assertEqual("INVALID_BASELINE", result["reason"])
        self.assertFalse(result["businessFailure"])


if __name__ == "__main__":
    unittest.main()
