"""Structural checks on the approved checkout, separate from the application runner."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def violations():
    contracts = ROOT / "B/assets/contracts"
    registered = (contracts / "index.txt").read_text(encoding="utf-8").splitlines()
    actual = {p.name for p in contracts.iterdir() if p.suffix in {".yml", ".yaml"}}
    if not actual or sorted(registered) != sorted(actual):
        yield "B contract index is incomplete or duplicated"
    for path in (ROOT / "B/review-engine").rglob("*.java"):
        if "com.procheck.cloud" in path.read_text(encoding="utf-8"):
            yield "B depends on C: " + str(path)
    # Business identifiers are derived from the B registry, never hardcoded into the checker.
    keys = set()
    for path in (ROOT / "B/assets").glob("*/impact.json"):
        spec = json.loads(path.read_bytes())
        keys.update([spec["repositoryId"], *spec["entries"], *spec["entries"].values(), *spec["alertRules"]])
    if not keys:
        yield "missing impact policies"
    for folder in ("C/governance", "C/cloud/app/src/main/java"):
        for path in (ROOT / folder).rglob("*"):
            if path.suffix in {".java", ".py"}:
                text = path.read_text(encoding="utf-8")
                if any(k in text for k in keys | actual):
                    yield "project identifier in C: " + str(path)


if __name__ == "__main__":
    errors = list(violations())
    print(json.dumps({"violations": errors}))
    sys.exit(1 if errors else 0)
