"""Generate and compare source-knowledge baselines from immutable Git blobs.

The baseline records raw Git blob/content digests and, when a Java declaration can be
parsed reliably, a position-independent AST digest per method. It never executes product
code and never changes product Git state. A digest change is a review/selection signal,
never a business failure or an override of human review conclusions.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    import javalang
    from javalang import tree as jt
except ImportError:  # pragma: no cover - reported as unparseable/precision gap
    javalang = None
    jt = None

ALGORITHM = "javalang-ast-json-sha256-v1"
BASELINE_VERSION = 1


class BaselineError(ValueError):
    pass


def _git(repo: Path, *args: str, binary: bool = False):
    proc = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, timeout=30)
    if proc.returncode != 0:
        raise BaselineError("GIT_ERROR")
    return proc.stdout if binary else proc.stdout.decode("utf-8")


def _valid_rev(commit: str) -> bool:
    import re
    return bool(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit or ""))


def blob_bytes(repo: Path, commit: str, path: str) -> bytes | None:
    if not _valid_rev(commit):
        raise BaselineError("INVALID_REVISION")
    proc = subprocess.run(["git", "cat-file", "blob", f"{commit}:{path}"], cwd=str(repo),
                          capture_output=True, timeout=30)
    if proc.returncode != 0:
        return None
    return proc.stdout


def blob_id(repo: Path, commit: str, path: str) -> str | None:
    proc = subprocess.run(["git", "rev-parse", f"{commit}:{path}"], cwd=str(repo),
                          capture_output=True, timeout=30)
    if proc.returncode != 0:
        return None
    return proc.stdout.decode().strip()


def _canonical(node: Any) -> Any:
    if isinstance(node, list):
        return [_canonical(item) for item in node]
    if hasattr(node, "attrs"):
        data = {"_node": type(node).__name__}
        for attr in node.attrs:
            if attr in {"position", "documentation"}:
                continue
            value = getattr(node, attr, None)
            if value is not None:
                data[attr] = _canonical(value)
        return data
    if isinstance(node, (str, int, float, bool)) or node is None:
        return node
    return repr(node)


def method_digest(method: Any) -> str:
    payload = json.dumps(_canonical(method), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _type_name(node: Any) -> str:
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    name = getattr(node, "name", None)
    if name is None:
        return str(node)
    args = getattr(node, "arguments", None) or []
    if args:
        return name + "<" + ",".join(_type_name(a.type if hasattr(a, "type") else a) for a in args) + ">"
    return name


def parse_methods(raw: bytes) -> tuple[str, list[dict[str, Any]], str | None]:
    """Return (parseStatus, methods, precisionLimit)."""
    if javalang is None:
        return "UNPARSEABLE", [], "JAVALANG_UNAVAILABLE"
    try:
        unit = javalang.parse.parse(raw.decode("utf-8-sig"))
    except Exception as exc:
        return "UNPARSEABLE", [], type(exc).__name__
    methods: list[dict[str, Any]] = []
    for _, cls in unit.filter(jt.ClassDeclaration):
        for member in cls.body:
            if isinstance(member, jt.MethodDeclaration):
                name = member.name
                params = ",".join(_type_name(p.type) for p in member.parameters)
                signature = f"{cls.name}#{name}({params})"
                line = getattr(member.position, "line", None)
                methods.append({"signature": signature, "name": name, "params": params,
                                "line": line, "digest": method_digest(member), "algorithm": ALGORITHM})
    methods.sort(key=lambda m: (m["signature"], m["line"] or 0))
    return "PARSED", methods, None


def _rule_metadata(assets_dir: Path, rule_ids: set[str]) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    rules_path = assets_dir / "rules.json"
    history_path = assets_dir / "review-history.json"
    revisions: dict[str, Any] = {}
    human: dict[str, list[dict[str, Any]]] = {}
    if rules_path.is_file():
        rules = json.loads(rules_path.read_text(encoding="utf-8")).get("rules", [])
        for rule in rules:
            if rule.get("id") in rule_ids:
                canonical = json.dumps(rule, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                revisions[rule["id"]] = {
                    "confirmation": rule.get("confirmation"),
                    "source": rule.get("source"),
                    "name": rule.get("name"),
                    "ruleDigest": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
                }
    if history_path.is_file():
        for record in json.loads(history_path.read_text(encoding="utf-8")).get("records", []):
            rid = record.get("rule")
            if rid in rule_ids:
                human.setdefault(rid, []).append({
                    "rule": rid, "decision": record.get("decision"),
                    "revision": record.get("revision"), "time": record.get("time"),
                    "author": record.get("author"),
                    "digest": hashlib.sha256(json.dumps(record, ensure_ascii=False, sort_keys=True,
                                                      separators=(",", ":")).encode("utf-8")).hexdigest(),
                })
    return revisions, human


def _bindings(spec_file: dict[str, Any], methods: list[dict[str, Any]], file_rules: list[str]) -> dict[str, list[str]]:
    mapping = spec_file.get("methods") or {}
    rule_ids: set[str] = set(file_rules)
    for meta in mapping.values():
        rule_ids.update(meta.get("rules", []))
    rules = sorted(rule_ids)
    interfaces = spec_file.get("interfaces") or []
    gates = spec_file.get("gates") or ["G03"]
    scenarios = spec_file.get("scenarios") or []
    return {"rules": rules, "interfaces": sorted(interfaces), "gates": sorted(gates),
            "scenarios": sorted(scenarios)}


def _enrich_methods(methods: list[dict[str, Any]], spec_file: dict[str, Any], file_rules: list[str],
                    plugins: dict[str, list[str]]) -> list[dict[str, Any]]:
    mapping = spec_file.get("methods") or {}
    enriched = []
    for method in methods:
        meta = dict(mapping.get(method["name"]) or {})
        rules = sorted(set(file_rules) | set(meta.get("rules", [])))
        if not rules:
            rules = sorted(plugins.get(method["name"], []))
        enriched.append(dict(method,
                             bindings={"rules": rules,
                                       "interfaces": sorted(set(spec_file.get("interfaces") or []) | set(meta.get("interfaces", []))),
                                       "gates": sorted(set(spec_file.get("gates") or ["G03"]) | set(meta.get("gates", []))),
                                       "scenarios": sorted(set(spec_file.get("scenarios") or []) | set(meta.get("scenarios", [])))},
                             explicitBinding=method["name"] in mapping))
    return enriched


def generate(spec_path: Path, repo: Path, commit: str) -> dict[str, Any]:
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    assets_dir = Path(spec_path).resolve().parent
    repository = spec.get("repositoryId")
    rules_by_method = spec.get("methodRuleBindings") or {}
    files = []
    all_rules: set[str] = set()
    for item in spec.get("files", []):
        path = item["path"]
        raw = blob_bytes(repo, commit, path)
        if raw is None:
            files.append({"path": path, "status": "MISSING", "blob": None, "sha256": None,
                          "parseStatus": "MISSING", "precision": "FILE", "methods": [],
                          "fileBindings": _bindings(item, [], item.get("rules", []))})
            all_rules.update(item.get("rules", []))
            continue
        sha = hashlib.sha256(raw).hexdigest()
        status, methods, precision_limit = parse_methods(raw)
        file_rules = item.get("rules", [])
        enriched = _enrich_methods(methods, item, file_rules, rules_by_method)
        for method in enriched:
            all_rules.update(method["bindings"]["rules"])
        all_rules.update(file_rules)
        files.append({
            "path": path, "status": "PRESENT", "blob": blob_id(repo, commit, path), "sha256": sha,
            "parseStatus": status, "precision": "METHOD" if status == "PARSED" and enriched else "FILE",
            "precisionLimit": precision_limit,
            "methods": enriched,
            "fileBindings": _bindings(item, [], file_rules),
        })
    revisions, human = _rule_metadata(assets_dir, all_rules)
    baseline = {
        "version": BASELINE_VERSION,
        "algorithm": {"methodDigest": ALGORITHM, "fileDigest": "sha256-raw-git-blob",
                      "unparseableFallback": "file-level-conservative-selection"},
        "repositoryId": repository,
        "sourceType": spec.get("sourceType", "PRODUCT_SOURCE"),
        "commit": commit,
        "gateIds": sorted(spec.get("gates") or ["G03"]),
        "interfaces": sorted(spec.get("interfaces") or []),
        "files": files,
        "ruleRevisions": revisions,
        "humanRecords": {rule: records for rule, records in sorted(human.items())},
    }
    canonical = json.dumps(baseline, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    baseline["baselineDigest"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return baseline


def _find_renamed(repo: Path, commit: str, missing_path: str) -> list[str]:
    try:
        names = _git(repo, "ls-tree", "-r", "--name-only", commit).splitlines()
    except BaselineError:
        return []
    basename = Path(missing_path).name
    return sorted(name for name in names if Path(name).name == basename and name != missing_path)


def _compare_file(expected: dict[str, Any], repo: Path, commit: str) -> dict[str, Any]:
    path = expected["path"]
    raw = blob_bytes(repo, commit, path)
    if raw is None:
        renamed = _find_renamed(repo, commit, path)
        return {"path": path, "classification": "renamed" if renamed else "missing",
                "renamedCandidates": renamed, "precision": "FILE",
                "bindings": expected.get("fileBindings", {}),
                "reason": "FILE_RENAMED" if renamed else "FILE_MISSING"}
    sha = hashlib.sha256(raw).hexdigest()
    if sha == expected.get("sha256"):
        return {"path": path, "classification": "unchanged", "precision": "METHOD"
                if expected.get("precision") == "METHOD" else "FILE"}
    status, methods, precision_limit = parse_methods(raw)
    if expected.get("parseStatus") != "PARSED" or status != "PARSED":
        return {"path": path, "classification": "unparseable" if status != "PARSED" else "changed",
                "precision": "FILE", "fileChanged": True, "sha256": sha,
                "bindings": expected.get("fileBindings", {}),
                "reason": "FILE_UNPARSEABLE" if status != "PARSED" else "FILE_SHA256_CHANGED",
                "precisionLimit": precision_limit or expected.get("precisionLimit")}
    old_methods = {m["signature"]: m for m in expected.get("methods", [])}
    new_methods = {m["signature"]: m for m in methods}
    changed, added, removed, unchanged_methods, limits = [], [], [], [], []
    for sig, old in old_methods.items():
        bindings = old.get("bindings", {})
        new = new_methods.get(sig)
        if new is None:
            removed.append({"signature": sig, "bindings": bindings, "reason": "METHOD_REMOVED"})
        elif new["digest"] != old["digest"]:
            changed.append({"signature": sig, "bindings": bindings, "reason": "METHOD_DIGEST_CHANGED",
                            "baselineDigest": old["digest"], "headDigest": new["digest"],
                            "algorithm": old.get("algorithm", ALGORITHM)})
        else:
            unchanged_methods.append(sig)
    fallback_bindings = expected.get("fileBindings", {})
    for sig, new in new_methods.items():
        if sig not in old_methods:
            added.append({"signature": sig, "bindings": fallback_bindings, "reason": "METHOD_ADDED",
                          "precision": "FILE_FALLBACK", "headDigest": new["digest"]})
            limits.append({"path": path, "signature": sig, "reason": "NO_METHOD_BASELINE_FILE_FALLBACK"})
    if changed or removed or added:
        classification = "changed"
    else:
        classification = "unchanged"
    return {"path": path, "classification": classification, "precision": "METHOD",
            "fileChanged": True, "sha256": sha, "changedMethods": changed,
            "removedMethods": removed, "addedMethods": added, "unchangedMethods": unchanged_methods,
            "methodChangedOutsideBaseline": not (changed or removed or added),
            "precisionLimits": limits}


def compare(baseline_path: Path, repo: Path, base: str | None, head: str | None = None,
            *, commit: str | None = None, interface_id: str | None = None) -> dict[str, Any]:
    """Read-only comparison of a baseline asset against a Git revision.

    `head` (or `commit` when provided, else `base`) is the compared revision. When both
    `base` and `head` are supplied, files changed between them that have no baseline entry
    are reported as `noBaseline`.
    """
    baseline = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
    if baseline.get("version") != BASELINE_VERSION or not isinstance(baseline.get("files"), list):
        return {"status": "INCOMPLETE", "reason": "INVALID_BASELINE", "businessFailure": False,
                "classifications": {"unchanged": [], "changed": [], "missing": [], "renamed": [],
                                    "unparseable": [], "noBaseline": []}, "reviewReasons": ["INVALID_BASELINE"]}
    target = commit or head or base
    if not target or not _valid_rev(target):
        return {"status": "INCOMPLETE", "reason": "INVALID_REVISION", "businessFailure": False}
    if interface_id is not None and baseline.get("interfaces") and interface_id not in baseline.get("interfaces"):
        return {"status": "PASS", "reason": "INTERFACE_NOT_IN_BASELINE", "businessFailure": False,
                "classifications": {"unchanged": [], "changed": [], "missing": [], "renamed": [],
                                    "unparseable": [], "noBaseline": []}, "reviewReasons": []}
    classes: dict[str, list[Any]] = {"unchanged": [], "changed": [], "missing": [], "renamed": [],
                                     "unparseable": [], "noBaseline": []}
    review_reasons: list[str] = []
    precision_limits: list[Any] = []
    baseline_paths = {f["path"] for f in baseline["files"]}
    for item in baseline["files"]:
        result = _compare_file(item, Path(repo), target)
        cls = result["classification"]
        if cls == "unchanged":
            classes["unchanged"].append(result)
        else:
            classes[cls].append(result)
            if cls == "changed":
                reasons = set()
                for group, tag in (("changedMethods", "METHOD_DIGEST_CHANGED"), ("removedMethods", "METHOD_REMOVED"),
                                   ("addedMethods", "METHOD_ADDED")):
                    for method in result.get(group, []):
                        reasons.add(method["reason"])
                if result.get("fileChanged") and not reasons:
                    reasons.add("FILE_SHA256_CHANGED")
                review_reasons.extend(sorted(reasons))
                if result.get("methodChangedOutsideBaseline"):
                    classes["changed"][-1]["reason"] = "FILE_CHANGED_OUTSIDE_BASELINE_METHODS"
                    review_reasons.append("FILE_CHANGED_OUTSIDE_BASELINE_METHODS")
            else:
                review_reasons.append(result["reason"])
            for limit in result.get("precisionLimits", []) + ([{"path": result["path"], "reason": result.get("precisionLimit")}]
                                                             if result.get("precisionLimit") else []):
                precision_limits.append(limit)
        if result.get("fileChanged"):
            precision_limits.extend(result.get("precisionLimits", []))
    if base and head and base != head:
        try:
            changed_files = [line for line in _git(Path(repo), "diff", "--name-only", base, head).splitlines() if line]
            for path in changed_files:
                if path not in baseline_paths:
                    entry = {"path": path, "classification": "noBaseline", "precision": "FILE",
                             "reason": "NO_BASELINE_FOR_FILE"}
                    classes["noBaseline"].append(entry)
                    review_reasons.append("NO_BASELINE_FOR_FILE")
        except BaselineError:
            review_reasons.append("GIT_DIFF_UNAVAILABLE")
    review_reasons = sorted(set(review_reasons))
    changed_any = any(classes[name] for name in ("changed", "missing", "renamed", "unparseable", "noBaseline"))
    status = "REVIEW" if changed_any else "PASS"
    return {
        "status": status,
        "repositoryId": baseline.get("repositoryId"),
        "baselineCommit": baseline.get("commit"),
        "comparedCommit": target,
        "baseCommit": base,
        "headCommit": head,
        "interfaceId": interface_id or (baseline.get("interfaces") or [None])[0],
        "businessFailure": False,
        "reviewRequired": changed_any,
        "reviewReasons": review_reasons,
        "precisionLimits": precision_limits,
        "classifications": classes,
        "ruleRevisions": baseline.get("ruleRevisions", {}),
        "humanRecords": baseline.get("humanRecords", {}),
        "note": "digest changes trigger review or re-selection only; they are not business failures and do not override human conclusions",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate")
    gen.add_argument("--spec", type=Path, required=True)
    gen.add_argument("--repo", type=Path, required=True)
    gen.add_argument("--commit", required=True)
    gen.add_argument("--output", type=Path, required=True)
    cmp_ = sub.add_parser("compare")
    cmp_.add_argument("--baseline", type=Path, required=True)
    cmp_.add_argument("--repo", type=Path, required=True)
    cmp_.add_argument("--commit")
    cmp_.add_argument("--base")
    cmp_.add_argument("--interface")
    cmp_.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.command == "generate":
        result = generate(args.spec, args.repo, args.commit)
        text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        args.output.write_text(text, encoding="utf-8")
        print(json.dumps({"status": "GENERATED", "files": len(result["files"]),
                          "baselineDigest": result["baselineDigest"]}, ensure_ascii=False))
        return 0
    result = compare(args.baseline, args.repo, args.base, args.commit, interface_id=args.interface)
    text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0 if result["status"] == "PASS" else 3 if result["status"] == "REVIEW" else 2


if __name__ == "__main__":
    raise SystemExit(main())
