"""Run this copy from an independently protected checkout, before any candidate code."""
import argparse
import hashlib
import json
from pathlib import Path
import sys


def inventory(root):
    files = {}
    def collect(path):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError("links are forbidden: " + str(path))
        if path.is_dir():
            for child in path.iterdir():
                if child.name in {"target", "__pycache__"} or (
                        path == root / "B/demo" and child.name in {".work", "fixture-repo"}):
                    continue
                collect(child)
        else:
            files[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    for name in ("pom.xml", "B", "C", "verification", "docs/04-参考资料/规范来源/p3c-1.7.0"):
        collect(root / name)
    return files


def compare(approved, candidate):
    if approved.resolve() == candidate.resolve():
        raise ValueError("independent checkout required")
    expected, actual = inventory(approved), inventory(candidate)
    return {"added": sorted(actual.keys() - expected.keys()),
            "removed": sorted(expected.keys() - actual.keys()),
            "changed": sorted(k for k in expected.keys() & actual.keys() if expected[k] != actual[k])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    delta = compare(Path(__file__).resolve().parents[1], args.candidate.resolve())
    print(json.dumps(delta, sort_keys=True))
    sys.exit(1 if any(delta.values()) else 0)
