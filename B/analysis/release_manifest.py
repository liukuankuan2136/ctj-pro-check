"""Business release manifest: deterministic candidate generation and read-only comparison.

Raw file SHA-256 binds exact bytes. Semantic SHA-256 binds a typed, reproducible view that
preserves data types, null-versus-missing keys, list order and dynamic-field treatment.
Generation only writes a candidate manifest; authorization/approval is external and is
represented by an independently supplied approved manifest reference.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

import yaml

MANIFEST_VERSION = 1
DYNAMIC_FIELDS = ("updatedAt", "generatedAt", "manifestGeneratedAt", "runId")
DEFAULT_COMPONENTS = {
    "rules": "B/assets/evcsp/business/rules.json",
    "contracts": "B/assets/contracts",
    "gates": "B/assets/evcsp/business/gates.json",
    "decisionTable": "B/assets/evcsp/business/g03-decision-table.json",
    "scenarios": "B/assets/evcsp/business/g03-scenarios.json",
    "requirements": "B/assets/evcsp/business/g03-requirements.json",
    "knowledgeBaseline": "B/assets/evcsp/business/g03-knowledge-baseline.json",
    "approvals": "B/assets/evcsp/business/review-history.json",
}
MISSING = object()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load_text(path: Path) -> Any:
    raw = path.read_bytes()
    if path.suffix.lower() in {".yml", ".yaml"}:
        try:
            value = yaml.safe_load(raw.decode("utf-8-sig"))
        except Exception as exc:
            raise ValueError("YAML_PARSE_ERROR:" + str(exc))
    else:
        try:
            value = json.loads(raw.decode("utf-8-sig"))
        except Exception as exc:
            raise ValueError("JSON_PARSE_ERROR:" + str(exc))
    return value


def normalize(value: Any) -> Any:
    """Remove documented dynamic fields; retain order, missing keys and explicit nulls."""
    if isinstance(value, Mapping):
        return {str(k): normalize(v) for k, v in value.items() if str(k) not in DYNAMIC_FIELDS}
    if isinstance(value, list):
        return [normalize(item) for item in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def typed(value: Any) -> Any:
    """Typed canonical representation: distinguishes bool/int/float/string/null/missing."""
    if value is MISSING:
        return ["missing"]
    if value is None:
        return ["null"]
    if isinstance(value, bool):
        return ["bool", value]
    if isinstance(value, int):
        return ["int", value]
    if isinstance(value, float):
        return ["number", value]
    if isinstance(value, str):
        return ["string", value]
    if isinstance(value, list):
        return ["list", [typed(item) for item in value]]
    if isinstance(value, Mapping):
        return ["object", [[str(key), typed(value[key])] for key in sorted(value)]]
    return ["other", str(value)]


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def semantic_digest(value: Any) -> str:
    return sha256_bytes(canonical({"typed": typed(normalize(value))}).encode("utf-8"))


def _component_files(root: Path, spec: str | Path) -> list[Path]:
    path = Path(spec)
    if not path.is_absolute():
        path = root / path
    if path.is_dir():
        return sorted([p for p in path.rglob("*") if p.is_file() and not p.name.startswith(".")], key=lambda p: p.as_posix())
    return [path]


def _build_component(root: Path, spec: str | Path) -> dict[str, Any]:
    files = _component_files(root, spec)
    entries = []
    aggregate_semantic: dict[str, Any] = {}
    for file in files:
        rel = file.relative_to(root).as_posix() if file.is_relative_to(root) else str(file)
        if not file.is_file():
            entries.append({"path": rel, "missing": True, "fileSha256": None,
                            "semanticSha256": semantic_digest(MISSING)})
            aggregate_semantic[rel] = None
            continue
        raw = file.read_bytes()
        try:
            parsed = _load_text(file)
            normalized = normalize(parsed)
            sem = semantic_digest(parsed)
            aggregate_semantic[rel] = normalized
        except ValueError:
            normalized = {"__unparsed__": sha256_bytes(raw)}
            sem = semantic_digest(normalized)
            aggregate_semantic[rel] = normalized
        entries.append({"path": rel, "missing": False, "fileSha256": sha256_bytes(raw),
                        "semanticSha256": sem, "semantic": normalized})
    # For single-file components expose semantic at top level for readable diffs.
    top_semantic = aggregate_semantic[entries[0]["path"]] if len(entries) == 1 else aggregate_semantic
    return {"files": entries, "semantic": top_semantic,
            "fileSha256": sha256_bytes(canonical([{k: v for k, v in e.items() if k != "semantic"} for e in entries]).encode()),
            "semanticSha256": semantic_digest(top_semantic)}


def build(root: Path, components: Mapping[str, str | Path] | None = None) -> dict[str, Any]:
    root = Path(root).resolve()
    chosen = dict(DEFAULT_COMPONENTS if components is None else components)
    manifest_components: dict[str, Any] = {}
    for name in sorted(chosen):
        manifest_components[name] = _build_component(root, chosen[name])
    body = {
        "manifestVersion": MANIFEST_VERSION,
        "manifestRole": "CANDIDATE",
        "dynamicFields": list(DYNAMIC_FIELDS),
        "semanticEncoding": "typed-json-preserve-order-null-vs-missing",
        "components": manifest_components,
    }
    body["candidateDigest"] = sha256_bytes(canonical(body).encode("utf-8"))
    return body


TEXT_KEYS = {"name", "title", "description", "notes", "source", "scope", "basis", "example",
             "jmxEvidence", "manualConfirmation", "label", "question", "summary", "reason"}
EXPECTATION_KEYS = {"expected", "expect", "deleteAllowed", "expectedHttpStatus", "expectedBusinessCode",
                    "expectedBusinessMessage", "code", "message", "allowed", "changed", "unchanged",
                    "postExpect", "initialExpect", "update", "delete", "preconditions", "otherStateChanges",
                    "relatedDataChanges", "deleteFlagChange", "upper", "lower"}
CHANNEL_KEYS = {"channel", "channelModel", "channelScenarios", "uploadType", "uploadTypes", "platformType",
                "callerUploadType", "callerAgency", "callerOrgId", "deleteBehavior", "resultBehaviors",
                "externalReachable", "simulationReachable", "simulationMode", "orgId", "agencyCode",
                "scenariosByChannel"}
EXCEPTION_KEYS = {"exceptions", "exception", "openQuestions", "coverageGap", "gaps", "gap", "legacyReportIds",
                  "mappings", "unknown", "unsupported"}
CHECKER_KEYS = {"automation", "checker", "checkers", "sourcePaths", "implementation", "currentImplementation",
                "capabilityGap", "precisionLimits", "precisionLimit", "methodDigest", "algorithm"}
ASSERTION_KEYS = {"assert", "assertions", "requiredAssertions", "readbackAssert", "byId", "readbackIdentity",
                  "identity", "evidenceRequirement", "expectedAssertions", "requirements", "fields", "byIdAssertions"}
CONFIRMATION_KEYS = {"confirmation", "reviewDecision", "decision", "manualConfirmationStatus", "status",
                     "records", "revision", "author", "userId", "time", "confirmations"}


def _classify_key(key: str, component: str) -> str | None:
    lowered = key
    if lowered in CONFIRMATION_KEYS or "confirm" in lowered.lower() or "review" in lowered.lower() and "Review" in lowered:
        return "confirmation"
    if lowered in CHANNEL_KEYS or any(token in lowered.lower() for token in ("channel", "uploadtype", "deletetype".replace("type", "behavior"))):
        return "channel"
    if lowered in ASSERTION_KEYS or "assert" in lowered.lower() or lowered.lower().endswith("byid") or lowered.lower() == "identity":
        return "assertion"
    if lowered in EXCEPTION_KEYS:
        return "exception"
    if lowered in CHECKER_KEYS:
        return "checker"
    if lowered in EXPECTATION_KEYS or lowered.lower().startswith("expected") or lowered.lower().startswith("expect"):
        return "businessExpectation"
    if lowered in TEXT_KEYS:
        return "text"
    defaults = {"requirements": "assertion", "approvals": "confirmation", "decisionTable": "channel",
                "knowledgeBaseline": "checker"}
    return defaults.get(component)


def _walk_changes(approved: Any, candidate: Any, path: list[str], component: str, out: list[dict[str, Any]]) -> None:
    if type(approved) is not type(candidate):
        if not (isinstance(approved, (int, float)) and isinstance(candidate, (int, float))
                and not isinstance(approved, bool) and not isinstance(candidate, bool)):
            out.append(_change(path, component, "TYPE_CHANGED", approved, candidate))
            return
    if isinstance(approved, Mapping) and isinstance(candidate, Mapping):
        for key in sorted(set(approved) | set(candidate)):
            if key not in approved:
                out.append(_change(path + [key], component, "ADDED", MISSING, candidate[key]))
            elif key not in candidate:
                out.append(_change(path + [key], component, "REMOVED", approved[key], MISSING))
            else:
                _walk_changes(approved[key], candidate[key], path + [key], component, out)
        return
    if isinstance(approved, list) and isinstance(candidate, list):
        for index in range(max(len(approved), len(candidate))):
            if index >= len(approved):
                out.append(_change(path + [f"[{index}]"], component, "ADDED", MISSING, candidate[index]))
            elif index >= len(candidate):
                out.append(_change(path + [f"[{index}]"], component, "REMOVED", approved[index], MISSING))
            else:
                _walk_changes(approved[index], candidate[index], path + [f"[{index}]"], component, out)
        return
    if approved != candidate:
        out.append(_change(path, component, "VALUE_CHANGED", approved, candidate))


def _change(path: list[str], component: str, kind: str, approved: Any, candidate: Any) -> dict[str, Any]:
    key_category = None
    for segment in reversed(path):
        if segment.startswith("["):
            continue
        category = _classify_key(segment, component)
        if category:
            key_category = category
            break
    category = key_category or _classify_key(component, component) or "text"
    return {"component": component, "path": ".".join(path), "changeType": kind,
            "category": category, "categories": [category],
            "approved": "<MISSING>" if approved is MISSING else approved,
            "candidate": "<MISSING>" if candidate is MISSING else candidate}


def _path_index(path: str) -> int | None:
    import re
    match = re.search(r"\.\[(\d+)\]", path)
    return int(match.group(1)) if match else None


def _records(semantic: Any, key: str) -> list[dict[str, Any]]:
    if isinstance(semantic, Mapping) and isinstance(semantic.get(key), list):
        return [row for row in semantic[key] if isinstance(row, dict)]
    return []


def _changed_rule_ids(changes: list[dict[str, Any]], approved: Mapping[str, Any],
                      candidate: Mapping[str, Any]) -> list[str]:
    ids: set[str] = set()
    old_records = _records(approved.get("components", {}).get("rules", {}).get("semantic"), "rules")
    new_records = _records(candidate.get("components", {}).get("rules", {}).get("semantic"), "rules")
    for change in changes:
        if change["component"] != "rules":
            continue
        index = _path_index(change["path"])
        if index is None:
            # object-keyed rule tables (if present in future): rules.<id>...
            parts = [p for p in change["path"].split(".") if p and not p.startswith("[")]
            if len(parts) >= 3 and parts[0] == "rules" and parts[1] == "rules":
                ids.add(parts[2])
            continue
        for records in (old_records, new_records):
            if 0 <= index < len(records) and isinstance(records[index].get("id"), str):
                ids.add(records[index]["id"])
    return sorted(ids)


def _approval_changes_for_rules(changes: list[dict[str, Any]], approved: Mapping[str, Any],
                                candidate: Mapping[str, Any]) -> set[str]:
    touched: set[str] = set()
    old_records = _records(approved.get("components", {}).get("approvals", {}).get("semantic"), "records")
    new_records = _records(candidate.get("components", {}).get("approvals", {}).get("semantic"), "records")
    for change in changes:
        if change["component"] != "approvals":
            continue
        index = _path_index(change["path"])
        if index is not None:
            for records in (old_records, new_records):
                if 0 <= index < len(records) and isinstance(records[index].get("rule"), str):
                    touched.add(records[index]["rule"])
        for key in ("approved", "candidate"):
            value = change.get(key)
            if isinstance(value, Mapping) and isinstance(value.get("rule"), str):
                touched.add(value["rule"])
            if "rule" in change["path"].split(".") and isinstance(value, str):
                touched.add(value)
    return touched


def compare_manifests(approved: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """Compare two manifests; approved input is the trusted reference, never self-reported."""
    if not isinstance(approved, dict) or not isinstance(candidate, dict):
        raise ValueError("INVALID_MANIFEST")
    for label, manifest in (("approved", approved), ("candidate", candidate)):
        if manifest.get("manifestVersion") != MANIFEST_VERSION or not isinstance(manifest.get("components"), dict):
            raise ValueError("INVALID_MANIFEST:" + label)
    changes: list[dict[str, Any]] = []
    component_status: dict[str, Any] = {}
    approved_components = approved["components"]
    candidate_components = candidate["components"]
    for name in sorted(set(approved_components) | set(candidate_components)):
        old = approved_components.get(name)
        new = candidate_components.get(name)
        if old is None:
            component_status[name] = "ADDED_COMPONENT"
            changes.append(_change([name], name, "ADDED", MISSING, "<COMPONENT>"))
            continue
        if new is None:
            component_status[name] = "REMOVED_COMPONENT"
            changes.append(_change([name], name, "REMOVED", "<COMPONENT>", MISSING))
            continue
        old_sem, new_sem = old.get("semantic"), new.get("semantic")
        file_changed = old.get("fileSha256") != new.get("fileSha256")
        semantic_changed = old.get("semanticSha256") != new.get("semanticSha256") or old_sem != new_sem
        if not file_changed and not semantic_changed:
            component_status[name] = "UNCHANGED"
            continue
        if old_sem == new_sem and not semantic_changed:
            # Only raw bytes changed (e.g. documented dynamic fields or formatting). Keep the
            # raw digest difference visible without treating it as a semantic rule change.
            component_status[name] = "BYTES_ONLY_CHANGED"
            continue
        component_status[name] = "CHANGED"
        before = len(changes)
        _walk_changes(old_sem, new_sem, [name], name, changes)
        if len(changes) == before:
            changes.append(_change([name], name, "FILE_BYTES_CHANGED", "<semantic-equal>", "<semantic-equal>"))
    changed_rule_ids = _changed_rule_ids(changes, approved, candidate)
    approval_touched = _approval_changes_for_rules(changes, approved, candidate)
    approval_reuse = sorted(set(changed_rule_ids) - approval_touched)
    summary: dict[str, int] = {}
    for change in changes:
        summary[change["category"]] = summary.get(change["category"], 0) + 1
    changed = bool(changes) or any(v == "CHANGED" for v in component_status.values())
    raw_bytes_only = [name for name, state in component_status.items() if state == "BYTES_ONLY_CHANGED"]
    review_reasons = sorted({c["category"] for c in changes})
    if approval_reuse:
        review_reasons.append("APPROVAL_NOT_UPDATED_FOR_CHANGED_RULES")
    if changed:
        review_reasons.append("APPROVED_MANIFEST_DIFFERS")
    return {
        "status": "CHANGED" if changed else "UNCHANGED",
        "verdict": "REVIEW" if changed else "PASS",
        "approvedReusable": not changed,
        "requiresReview": changed,
        "approvedManifestDigest": sha256_bytes(canonical(approved).encode("utf-8")),
        "candidateManifestDigest": sha256_bytes(canonical(candidate).encode("utf-8")),
        "componentStatus": component_status,
        "rawBytesOnlyChanges": raw_bytes_only,
        "changeCategories": dict(sorted(summary.items())),
        "changes": changes,
        "changedRuleIds": changed_rule_ids,
        "approvalReuseDetected": bool(approval_reuse),
        "approvalsNotUpdatedForRules": approval_reuse,
        "reviewReasons": sorted(set(review_reasons)),
        "trustedReference": "external-approved-manifest",
    }


def load_manifest(value: str | Path | dict[str, Any]) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    path = Path(value)
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate-candidate", help="write a candidate manifest only; never mutates approved baseline")
    gen.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    gen.add_argument("--output", type=Path, required=True)
    cmp_ = sub.add_parser("compare", help="read-only compare approved manifest with candidate manifest")
    cmp_.add_argument("--approved", type=Path, required=True)
    cmp_.add_argument("--candidate", type=Path, required=True)
    cmp_.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.command == "generate-candidate":
        manifest = build(args.root)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps({"status": "CANDIDATE_GENERATED", "candidateDigest": manifest["candidateDigest"]}, ensure_ascii=False))
        return 0
    try:
        approved = load_manifest(args.approved)
        candidate = load_manifest(args.candidate)
        result = compare_manifests(approved, candidate)
    except (OSError, ValueError) as exc:
        result = {"status": "INCOMPLETE", "verdict": "INCOMPLETE", "reason": str(exc), "requiresReview": True}
    text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0 if result.get("status") == "UNCHANGED" else 3 if result.get("status") == "CHANGED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
