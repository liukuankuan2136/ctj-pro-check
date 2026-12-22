"""Tests for static discovery, without a product checkout or a running service."""
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "B"))
from analysis.audit_watch import inventory
from analysis.graph import Graph
from analysis.merge_classes import merge


class Audit(unittest.TestCase):
    def test_owner_overload_cycle_and_type_only(self):
        entry = "web.Controller:download(api.Request)"
        direct = "service.Helper:convert()"
        indirect = "other.Helper:convert()"
        node = "service.Helper:other()"
        nested = "model.Invoice$Builder:build()"
        mapper = "store.RecordMapper:select()"
        signatures = [entry, direct, indirect, node, nested, mapper, "api.Request:getId()",
                      "service.Helper:unused()", "web.Controller:download()"]
        calls = {(entry, direct), (direct, node), (node, indirect), (indirect, entry),
                 (entry, nested), (direct, mapper), (node, "lib.Unknown:read()")}
        g = Graph({m: [["1", "void"]] for m in signatures},
                  {m: m.partition("(")[0] for m in signatures}, calls)
        def watch(pkg, symbol):
            return {"symbol": symbol, "file": f"app/src/main/java/{pkg}/{symbol.split('#')[0]}.java"}
        rows = [watch("web", "Controller#download"), watch("api", "Request"),
                watch("service", "Helper#convert"), watch("service", "Helper#unused"),
                watch("model", "Invoice"), watch("missing", "Removed")]
        with self.assertRaises(ValueError):
            inventory(g, "web.Controller:download", rows)
        report = inventory(g, entry, rows)
        self.assertEqual([r["status"] for r in report["watches"]],
                         ["REACHABLE", "TYPE_ONLY", "REACHABLE", "NO_PATH", "REACHABLE", "MISSING_DEFINITION"])
        self.assertEqual(report["unresolvedTargets"], 1)
        extra = {m["class"]: m for m in report["candidates"]}
        self.assertTrue(extra["service.Helper"]["partlyWatched"])
        self.assertFalse(extra["other.Helper"]["partlyWatched"])
        self.assertEqual(extra["store.RecordMapper"]["shortestPath"], [entry, direct, mapper])

    def test_merge_excludes_tests_and_rejects_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("a", "b"):
                module = root / name
                for folder in ("classes", "test-classes"):
                    path = module / "target" / folder
                    path.mkdir(parents=True)
                    (path / (name + ".class")).write_bytes(b"test")
                (module / "pom.xml").touch()
            result = merge(root, root / "one.jar")
            self.assertEqual(result["modules"], {"a": 1, "b": 1})
            with zipfile.ZipFile(root / "one.jar") as jar:
                self.assertEqual(jar.namelist(), ["a.class", "b.class"])
            self.assertEqual(result, merge(root, root / "two.jar"))
            (root / "b/target/classes/a.class").touch()
            with self.assertRaises(ValueError):
                merge(root, root / "duplicate.jar")


if __name__ == "__main__":
    unittest.main()
