"""Run this copy from an independently protected checkout, before any candidate code."""
import argparse
import hashlib
import json
from pathlib import Path
import sys


INCLUDED_SCOPES = ("pom.xml", "B", "C", "verification", "docs/04-参考资料/规范来源/p3c-1.7.0")
EXCLUDED_PATHS = {
    "**/target": "构建输出目录，由受保护构建任务从批准源码重新生成，不参与源码基线比较",
    "**/__pycache__": "Python 字节码缓存，不参与源码基线比较",
    "B/demo/.work": "本地演示临时工作目录",
    "B/demo/fixture-repo": "本地演示临时 Git 仓库",
}


def coverage():
    """List what the guard protects and what is intentionally excluded."""
    return {
        "approvedRoot": "path of verification/guard.py (must be launched from approved read-only copy)",
        "included": list(INCLUDED_SCOPES),
        "exclusions": dict(EXCLUDED_PATHS),
        "note": "build scripts (pom.xml), policies/rules/assets/configs (B), governance/cloud/executors (C) and independent checks (verification) are hashed; target and caches are regenerated from approved sources",
    }


def inventory(root):
    files = {}
    def excluded(path):
        if path.name in {"target", "__pycache__"}:
            return True
        if path.parent == root / "B/demo" and path.name in {".work", "fixture-repo"}:
            return True
        return False

    def collect(path):
        if not path.exists() and not path.is_symlink():
            return
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError("links are forbidden: " + str(path))
        if path.is_dir():
            for child in path.iterdir():
                if excluded(child):
                    continue
                collect(child)
        else:
            files[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    for name in INCLUDED_SCOPES:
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
    parser.add_argument("candidate", type=Path, nargs="?")
    parser.add_argument("--coverage", action="store_true")
    args = parser.parse_args()
    if args.coverage:
        print(json.dumps(coverage(), ensure_ascii=False, indent=2))
        sys.exit(0)
    if args.candidate is None:
        parser.error("candidate is required")
    delta = compare(Path(__file__).resolve().parents[1], args.candidate.resolve())
    print(json.dumps(delta, sort_keys=True))
    sys.exit(1 if any(delta.values()) else 0)
