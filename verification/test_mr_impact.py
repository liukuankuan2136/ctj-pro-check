"""MR graph selection and failure boundaries, without Java or customer data."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "B"))
from analysis import graph, mr_impact


class Impact(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        self.policy = json.loads((ROOT / "B/assets/evcsp/impact.json").read_bytes())
        self.repo = self.policy["repositoryId"]
        rule, self.key = next(iter(self.policy["alertRules"].items()))
        self.binding = [rule, "4", "mr-code-change." + self.key, "4"]
        self.commits = ["a" * 40, "b" * 40]

    def run_analysis(self):
        return mr_impact.analyze(self.policy, self.directory, self.repo, *self.commits, [self.binding])

    def stage(self):
        for revision in self.commits:
            folder = self.directory / revision
            folder.mkdir()
            (folder / "application.jar").write_bytes(b"fixture")
            (folder / "manifest.json").write_text(json.dumps({
                "repositoryId": self.repo, "commit": revision,
                "sha256": graph.digest(folder / "application.jar")}), encoding="utf-8")

    def test_wrong_version_never_selects_v4(self):
        self.binding[-1] = "3"
        self.assertEqual(self.run_analysis()["status"], "NO_BINDING")

    def test_missing_artifact_is_explicit(self):
        self.assertEqual(self.run_analysis()["status"], "MISSING_ARTIFACT")

    def test_reject_other_revision_and_repository(self):
        self.stage()
        other = self.commits[1]
        for repo, sha in [(self.repo, other), ("other", self.commits[0])]:
            (self.directory / self.commits[0] / "manifest.json").write_text(json.dumps({
                "repositoryId": repo, "commit": sha, "sha256": "a" * 64}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "binding mismatch"):
                self.run_analysis()

    def test_reject_changed_jar(self):
        self.stage()
        (self.directory / self.commits[1] / "application.jar").write_bytes(b"modified")
        self.commits.reverse()
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            self.run_analysis()

    def test_deleted_entry_and_unmapped_change_retain_old_path(self):
        self.stage()
        entry = self.policy["entries"][self.key]
        before = graph.Graph({entry: [], "helper": [], "other": []}, {entry: entry}, {(entry, "helper")})
        after = graph.Graph({"unrelated": []}, {}, set())
        with patch.object(graph, "extract", side_effect=[before, after]):
            report = self.run_analysis()
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(report["missingEntries"], [{"version": "head", "id": self.key}])
        self.assertEqual(report["unmappedCount"], 2)
        self.assertIn([entry, "helper"], [row["path"] for row in report["paths"]])


if __name__ == "__main__":
    unittest.main()
