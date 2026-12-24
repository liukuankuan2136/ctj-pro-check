"""Validate canonical EVCSP business rule/gate/interface/scenario assets.

Canonical machine-readable assets live in B/assets/evcsp/business and mirror the
analysis ledgers under docs/07-外部接口业务分析/ledgers. Validation covers
reference integrity, content quality (encoding/control/mojibake), required
business fields, human-confirmation consistency and mirror equality.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ASSETS = ROOT / "B/assets/evcsp/business"
DEFAULT_LEDGERS = ROOT / "docs/07-外部接口业务分析/ledgers"

FILES = {
    "interfaces": "interfaces.json",
    "scenarios": "scenarios.json",
    "rules": "rules.json",
    "gates": "gates.json",
    "review": "review-history.json",
}
LEDGER_FILES = {
    "interfaces": "01-外部接口清单.json",
    "scenarios": "02-测试场景清单.json",
    "rules": "03-业务规则清单.json",
    "review": "04-人工确认清单.json",
    "gates": "05-业务门禁清单.json",
}
CONFIRMATIONS = {"CONFIRMED", "PENDING", "SKIPPED", "CANDIDATE", "SOURCE_CHECK"}
POLICIES = {"observe", "shadow", "block"}
DECISIONS = {"ADOPT", "REVISE", "SKIP", "PENDING", "KEEP"}
DECISION_TO_CONFIRMATION = {"ADOPT": "CONFIRMED", "REVISE": "CONFIRMED", "KEEP": "CONFIRMED",
                            "SKIP": "SKIPPED", "PENDING": "PENDING"}
REVIEW_CONFIRMED = {"ADOPT", "REVISE", "KEEP"}
SF_RE = re.compile(r"SF\d{4}")

REQUIRED_FIELDS = {
    "rules": ("id", "name", "layer", "object", "scope", "interfaces", "scenarios", "description",
              "expected", "basis", "source", "confirmation", "automation", "evidenceRequirement"),
    "interfaces": ("id", "name", "category", "path", "method", "coveredByWorkbook", "purpose", "auth"),
    "scenarios": ("scenarioId", "caseCode", "name", "templateId", "goal", "applicableVouTypes", "interfaces",
                  "sequence", "preconditions", "inputData", "contextPassing", "intermediateState",
                  "finalState", "expectedResult", "exceptionResult", "sideEffects", "cleanup",
                  "relatedRules", "gaps"),
    "gates": ("id", "name", "goal", "boundary", "scope", "interfaces", "rules", "originalCases", "scenarios",
              "trigger", "sourcePaths", "testData", "positiveCases", "negativeCases", "assertions",
              "checkers", "evidence", "decisionRules", "uncoveredHandling", "executionPolicy",
              "maturity", "missingCapabilities"),
    "review": ("capability", "rule", "decision", "revision", "author", "time", "expected", "basis"),
}


def load_json(path: Path) -> Any:
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path}: invalid UTF-8: {exc}") from exc
    return json.loads(text)


def load_assets(directory: Path = DEFAULT_ASSETS) -> dict[str, Any]:
    return {key: load_json(directory / name) for key, name in FILES.items()}


def has_cjk(text: str) -> bool:
    return any("一" <= ch <= "鿿" for ch in text)


def has_meaningful_text(text: str) -> bool:
    """CJK text or CJK punctuation; catches punctuation-only double-encoded fragments."""
    return any(("一" <= ch <= "鿿") or ("　" <= ch <= "〿") or ("＀" <= ch <= "￯")
               or ch in "、。；：（）“”‘’！？【】《》·—…" for ch in text)


def _decode_mojibake_run(run: str) -> str | None:
    if not any(ord(ch) >= 128 for ch in run):
        return None
    for encoding in ("latin-1", "cp1252"):
        try:
            fixed = run.encode(encoding).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
        if fixed != run and has_meaningful_text(fixed):
            return fixed
    return None


def mojibake_fragments(text: str) -> list[str]:
    """Return decodable mojibake fragments found in a string (mixed strings supported)."""
    fragments: list[str] = []
    run: list[str] = []

    def flush() -> None:
        nonlocal run
        if run:
            fixed = _decode_mojibake_run("".join(run))
            if fixed is not None:
                fragments.append(fixed[:80])
            run = []

    for ch in text:
        if ord(ch) <= 255:
            run.append(ch)
        else:
            flush()
    flush()
    return fragments


def control_chars(text: str) -> list[str]:
    """C0 (except tab/newline/CR), DEL U+007F and C1 U+0080-U+009F are invalid data."""
    return [f"U+{ord(ch):04X}" for ch in text
            if (ord(ch) < 32 and ch not in "\t\n\r") or ord(ch) == 0x7F or 0x80 <= ord(ch) <= 0x9F]


def suspicious_codes(text: str, limit: int = 12) -> list[str]:
    codes: list[str] = []
    for ch in text:
        if ord(ch) >= 0x80 or ord(ch) == 0x7F or ord(ch) < 32:
            code = f"U+{ord(ch):04X}"
            if code not in codes:
                codes.append(code)
                if len(codes) >= limit:
                    break
    return codes


def content_issue(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    if "�" in value:
        return "REPLACEMENT_CHAR"
    # Mojibake is checked before C1 controls because double-encoded UTF-8 bytes
    # commonly land in U+0080-U+009F; report the recoverable encoding damage.
    if mojibake_fragments(value):
        return "MOJIBAKE"
    if control_chars(value):
        return "CONTROL_CHAR"
    return None


def _walk_texts(node: Any, path: str = ""):
    """Yield (path, text, kind) for every string value AND JSON object key."""
    if isinstance(node, str):
        yield path, node, "value"
    elif isinstance(node, Mapping):
        for key, value in node.items():
            raw_key = str(key)
            key_path = f"{path}.{raw_key}" if path else raw_key
            yield key_path, raw_key, "key"
            yield from _walk_texts(value, key_path)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _walk_texts(value, f"{path}[{index}]")


def _walk_strings(node: Any, path: str = ""):
    """Compatibility helper: all text values and keys."""
    for text_path, text, _ in _walk_texts(node, path):
        yield text_path, text


def _record_id(record: Mapping[str, Any]) -> str:
    for key in ("id", "scenarioId", "rule", "capability"):
        if key in record:
            return str(record[key])
    return "?"


def _required_ok(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    return True


EMPTY_FIELDS_ALLOWED = {
    # Source checks and GW boundary rules legitimately have no scenario mapping yet.
    "rules": {"scenarios"},
}


def _check_text(collection: str, rid: str, path: str, value: str, kind: str, errors: list[str]) -> None:
    issue = content_issue(value)
    if issue is None:
        return
    scope = "key" if kind == "key" else "value"
    if issue == "CONTROL_CHAR":
        chars = ",".join(control_chars(value))
        detail = f"scope={scope} chars={chars}"
    elif issue == "MOJIBAKE":
        sample = "; ".join(mojibake_fragments(value))[:80]
        codes = ",".join(suspicious_codes(value))
        detail = f"scope={scope} decodable fragment e.g. {sample} codes={codes}"
    else:
        detail = f"scope={scope} U+FFFD present"
    errors.append(f"{FILES[collection]}: record={rid} field={path} type={issue} detail={detail}")


def _check_quality(collection: str, records: list[Mapping[str, Any]], errors: list[str]) -> None:
    for record in records:
        rid = _record_id(record)
        for field in REQUIRED_FIELDS.get(collection, ()):
            if field not in record:
                errors.append(f"{FILES[collection]}: record={rid} field={field} type=MISSING_FIELD detail=required key absent")
            elif field in EMPTY_FIELDS_ALLOWED.get(collection, set()):
                if not isinstance(record[field], (list, dict, str)):
                    errors.append(f"{FILES[collection]}: record={rid} field={field} type=INVALID_FIELD detail=expected list/object/string")
            elif not _required_ok(record[field]):
                errors.append(f"{FILES[collection]}: record={rid} field={field} type=EMPTY_FIELD detail=required business field is empty")
        for path, value, kind in _walk_texts(record):
            _check_text(collection, rid, path, value, kind, errors)


MAIN_KEYS = {"interfaces": "interfaces", "scenarios": "scenarios", "rules": "rules",
             "gates": "gates", "review": "records"}


def _check_meta_quality(collection: str, asset: Mapping[str, Any], errors: list[str]) -> None:
    """Check top-level metadata such as summary/categories keys and values too."""
    main_key = MAIN_KEYS.get(collection)
    for key, value in asset.items():
        if key == main_key:
            continue
        meta = {key: value}
        for path, text, kind in _walk_texts(meta):
            _check_text(collection, "-", path, text, kind, errors)


def _check_unique(items: list[dict[str, Any]], key: str, label: str, errors: list[str]) -> dict[str, dict]:
    index: dict[str, dict] = {}
    for item in items:
        value = item.get(key)
        if not isinstance(value, str) or not value:
            errors.append(f"{FILES[label]}: record={_record_id(item)} field={key} type=MISSING_ID detail=missing {key}")
            continue
        if value in index:
            errors.append(f"{FILES[label]}: record={value} field={key} type=DUPLICATE_ID detail=duplicate {key}")
        index[value] = item
    return index


def _check_confirmations(rules: list[dict[str, Any]], review_records: list[dict[str, Any]] | None, errors: list[str]) -> None:
    decisions: dict[str, dict[str, Any]] = {}
    for record in review_records or []:
        rule_id = record.get("rule")
        if not rule_id:
            continue
        if rule_id in decisions:
            # multiple revisions are allowed; keep highest revision
            if int(record.get("revision", 0)) > int(decisions[rule_id].get("revision", 0)):
                decisions[rule_id] = record
        else:
            decisions[rule_id] = record
    rule_ids = {rule.get("id") for rule in rules}
    for rule_id, record in decisions.items():
        if rule_id not in rule_ids:
            errors.append(f"{FILES['review']}: record={rule_id} field=rule type=ORPHAN_REVIEW detail=no matching rule asset")
        decision = record.get("decision")
        if decision not in DECISIONS:
            errors.append(f"{FILES['review']}: record={rule_id} field=decision type=INVALID_DECISION detail={decision}")
    for rule in rules:
        rid = rule.get("id")
        confirmation = rule.get("confirmation")
        if confirmation not in CONFIRMATIONS:
            errors.append(f"{FILES['rules']}: record={rid} field=confirmation type=INVALID_CONFIRMATION detail={confirmation}")
        if confirmation == "SOURCE_CHECK":
            if rule.get("layer") != "implementation_check":
                errors.append(f"{FILES['rules']}: record={rid} field=layer type=LAYER_MISMATCH detail=SOURCE_CHECK requires implementation_check")
            continue
        decision = decisions.get(rid)
        if confirmation == "CONFIRMED":
            if not decision or decision.get("decision") not in REVIEW_CONFIRMED:
                errors.append(f"{FILES['rules']}: record={rid} field=confirmation type=CONFIRMATION_WITHOUT_REVIEW detail=CONFIRMED requires ADOPT/REVISE/KEEP review")
        elif confirmation in {"PENDING", "SKIPPED"}:
            expected_decisions = {"PENDING"} if confirmation == "PENDING" else {"SKIP"}
            if decision and decision.get("decision") not in expected_decisions:
                errors.append(f"{FILES['rules']}: record={rid} field=confirmation type=CONFIRMATION_REVIEW_MISMATCH detail={confirmation} vs {decision.get('decision')}")
            if confirmation == "PENDING" and not str(rule.get("openQuestions", "")).strip():
                errors.append(f"{FILES['rules']}: record={rid} field=openQuestions type=PENDING_WITHOUT_QUESTION detail=PENDING rule needs openQuestions")
        elif confirmation == "CANDIDATE":
            if decision:
                errors.append(f"{FILES['rules']}: record={rid} field=confirmation type=CANDIDATE_HAS_REVIEW detail=CANDIDATE must not have human review decision")
    return decisions


def validate_assets(assets: dict[str, Any], ledgers: dict[str, Any] | None = None) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    interfaces = assets["interfaces"].get("interfaces", [])
    scenarios = assets["scenarios"].get("scenarios", [])
    rules = assets["rules"].get("rules", [])
    gates = assets["gates"].get("gates", [])
    review_records = assets.get("review", {}).get("records", [])

    iface_index = _check_unique(interfaces, "id", "interfaces", errors)
    scenario_index = _check_unique(scenarios, "scenarioId", "scenarios", errors)
    rule_index = _check_unique(rules, "id", "rules", errors)
    gate_index = _check_unique(gates, "id", "gates", errors)
    review_unique = _check_unique(review_records, "rule", "review", errors) if review_records else {}

    for collection, records in (("interfaces", interfaces), ("scenarios", scenarios), ("rules", rules),
                                ("gates", gates), ("review", review_records)):
        _check_quality(collection, records, errors)
        _check_meta_quality(collection, assets.get(collection, {}), errors)

    for scenario in scenarios:
        for iface in scenario.get("interfaces", []):
            if iface not in iface_index:
                errors.append(f"{FILES['scenarios']}: record={scenario.get('scenarioId')} field=interfaces type=UNKNOWN_REFERENCE detail={iface}")
        for gate in scenario.get("gates", []):
            if gate not in gate_index:
                errors.append(f"{FILES['scenarios']}: record={scenario.get('scenarioId')} field=gates type=UNKNOWN_REFERENCE detail={gate}")

    confirmation_counts: dict[str, int] = {}
    layer_counts: dict[str, int] = {}
    for rule in rules:
        rid = rule.get("id")
        confirmation = rule.get("confirmation")
        confirmation_counts[confirmation] = confirmation_counts.get(confirmation, 0) + 1
        layer_counts[rule.get("layer", "unknown")] = layer_counts.get(rule.get("layer", "unknown"), 0) + 1
        if not rule.get("interfaces"):
            errors.append(f"{FILES['rules']}: record={rid} field=interfaces type=EMPTY_FIELD detail=rule needs interfaces or explicit global marker")
        for iface in rule.get("interfaces", []):
            if iface not in iface_index:
                errors.append(f"{FILES['rules']}: record={rid} field=interfaces type=UNKNOWN_REFERENCE detail={iface}")
        for sid in rule.get("scenarios", []):
            if sid not in scenario_index:
                errors.append(f"{FILES['rules']}: record={rid} field=scenarios type=UNKNOWN_REFERENCE detail={sid}")

    _check_confirmations(rules, review_records, errors)

    gate_states: dict[str, str] = {}
    for gate in gates:
        gid = gate.get("id")
        for iface in gate.get("interfaces", []):
            if iface not in iface_index:
                errors.append(f"{FILES['gates']}: record={gid} field=interfaces type=UNKNOWN_REFERENCE detail={iface}")
        for rid in gate.get("rules", []):
            if rid == "ALL":
                continue
            if rid not in rule_index:
                errors.append(f"{FILES['gates']}: record={gid} field=rules type=UNKNOWN_REFERENCE detail={rid}")
        scenario_refs: set[str] = set()
        for entry in gate.get("scenarios", []):
            if isinstance(entry, str):
                scenario_refs.update(SF_RE.findall(entry))
        for sid in scenario_refs:
            if sid not in scenario_index:
                errors.append(f"{FILES['gates']}: record={gid} field=scenarios type=UNKNOWN_REFERENCE detail={sid}")
        gate_states[gid] = gate.get("maturity", "L0")

    if ledgers is not None:
        for key, ledger in ledgers.items():
            if ledger != assets[key]:
                errors.append(f"{FILES[key]}: record=- field=mirror type=MIRROR_MISMATCH detail=B asset differs from docs ledger {LEDGER_FILES[key]}")

    summary = {
        "interfaces": len(interfaces),
        "scenarios": len(scenarios),
        "rules": len(rules),
        "gates": len(gates),
        "reviewRecords": len(review_records),
        "confirmations": dict(sorted(confirmation_counts.items())),
        "layers": dict(sorted(layer_counts.items())),
        "gateMaturity": dict(sorted(gate_states.items())),
    }
    return errors, summary


def load_ledgers(directory: Path = DEFAULT_LEDGERS) -> dict[str, Any]:
    return {key: load_json(directory / name) for key, name in LEDGER_FILES.items() if (directory / name).exists()}


def enforceable(gate: dict[str, Any], rules: dict[str, dict[str, Any]]) -> tuple[bool, list[str]]:
    """A gate may only be enforced (block) when every linked business rule is confirmed."""
    blockers: list[str] = []
    policy = gate.get("enforcement", gate.get("executionPolicy", "observe"))
    if policy in {"block", "enforce", "必过"} or str(policy).lower().startswith("block"):
        for rid in gate.get("rules", []):
            if rid == "ALL":
                blockers.append("gate references ALL rules; explicit list required for enforcement")
                continue
            rule = rules.get(rid)
            if not rule:
                blockers.append(f"unknown rule {rid}")
                continue
            if rule.get("confirmation") != "CONFIRMED":
                blockers.append(f"{rid} is {rule.get('confirmation')}, not CONFIRMED")
    return not blockers, blockers


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, default=DEFAULT_ASSETS)
    parser.add_argument("--ledgers", type=Path, default=DEFAULT_LEDGERS)
    parser.add_argument("--no-mirror", action="store_true", help="skip comparing B assets with docs ledgers")
    args = parser.parse_args()
    try:
        assets = load_assets(args.assets)
        ledgers = None if args.no_mirror else load_ledgers(args.ledgers)
        errors, summary = validate_assets(assets, ledgers)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}")
        return 1
    for error in errors:
        print("ERROR:", error)
    print(json.dumps({"valid": not errors, "summary": summary}, ensure_ascii=False, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
