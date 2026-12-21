"""Exercise the independent collector against the actual packaged cloud, using a temporary Git repo."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from collect import fetch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "B/demo"))
from verify import ADMIN, Cloud


class CloudProof(unittest.TestCase):
    def test_collector_matches_cloud_run(self):
        with TemporaryDirectory() as tmp:
            cloud = Cloud(Path(tmp))
            try:
                cloud.start()
                run = cloud.runtime(cloud.scan())
                origin = "http://127.0.0.1:" + str(cloud.port)
                captured = json.loads(fetch(origin, run["runId"], ADMIN))
                self.assertEqual(cloud.head, captured["headSha"])
                self.assertEqual(cloud.base, captured["baseSha"])
                self.assertEqual(run, captured)
                self.assertTrue(captured["newHits"])
                with self.assertRaises(ValueError):
                    fetch(origin, run["runId"], "invalid")
            finally:
                cloud.stop()


if __name__ == "__main__":
    unittest.main()
