"""Validate canonical EVCSP business rule/gate/interface/scenario assets.

The canonical machine-readable assets live in B/assets/evcsp/business and mirror
the analysis ledgers under docs/07-外部接口业务分析/ledgers. This module checks
reference integrity and keeps the mirror honest; it never executes product code
and never turns candidate rules into enforced gates.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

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
SF_RE = re.compile(r"SF\d{4}")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_assets(directory: Path = DEFAULT_ASSETS) -> dict[str, Any]:
    return {key: load_json(directory / name) for key, name in FILES.items()}


def _check_unique(items: list[dict[str, Any]], key: str, label: str, errors: list[str]) -> dict[str, dict]:
    index: dict[str, dict] = {}
    for item in items:
        value = item.get(key)
        if not isinstance(value, str) or not value:
            errors.append(f"{label}: missing {key}")
            continue
        if value in index:
            errors.append(f"{label}: duplicate {key} {value}")
        index[value] = item
    return index


def validate_assets(assets: dict[str, Any], ledgers: dict[str, Any] | None = None) -> tuple[list[str], dict[str, Any]]:
    """Return (errors, summary). Warnings are reported as 'warning:' prefixed errors."""
    errors: list[str] = []
    interfaces = assets["interfaces"].get("interfaces", [])
    scenarios = assets["scenarios"].get("scenarios", [])
    rules = assets["rules"].get("rules", [])
    gates = assets["gates"].get("gates", [])

    iface_index = _check_unique(interfaces, "id", "interface", errors)
    scenario_index = _check_unique(scenarios, "scenarioId", "scenario", errors)
    rule_index = _check_unique(rules, "id", "rule", errors)
    gate_index = _check_unique(gates, "id", "gate", errors)

    for scenario in scenarios:
        for iface in scenario.get("interfaces", []):
            if iface not in iface_index:
                errors.append(f"scenario {scenario.get('scenarioId')}: unknown interface {iface}")
        for gate in scenario.get("gates", []):
            if gate not in gate_index:
                errors.append(f"scenario {scenario.get('scenarioId')}: unknown gate {gate}")

    confirmation_counts: dict[str, int] = {}
    layer_counts: dict[str, int] = {}
    for rule in rules:
        rid = rule.get("id")
        confirmation = rule.get("confirmation")
        confirmation_counts[confirmation] = confirmation_counts.get(confirmation, 0) + 1
        layer_counts[rule.get("layer", "unknown")] = layer_counts.get(rule.get("layer", "unknown"), 0) + 1
        if confirmation not in CONFIRMATIONS:
            errors.append(f"rule {rid}: invalid confirmation {confirmation}")
        if confirmation == "SOURCE_CHECK" and rule.get("layer") != "implementation_check":
            errors.append(f"rule {rid}: SOURCE_CHECK must use implementation_check layer")
        if not rule.get("interfaces"):
            errors.append(f"rule {rid}: no interfaces (use empty list only for truly global rules)")
        for iface in rule.get("interfaces", []):
            if iface not in iface_index:
                errors.append(f"rule {rid}: unknown interface {iface}")
        for sid in rule.get("scenarios", []):
            if sid not in scenario_index:
                errors.append(f"rule {rid}: unknown scenario {sid}")

    gate_states: dict[str, str] = {}
    for gate in gates:
        gid = gate.get("id")
        for iface in gate.get("interfaces", []):
            if iface not in iface_index:
                errors.append(f"gate {gid}: unknown interface {iface}")
        for rid in gate.get("rules", []):
            if rid == "ALL":
                continue
            if rid not in rule_index:
                errors.append(f"gate {gid}: unknown rule {rid}")
        scenario_refs: set[str] = set()
        for entry in gate.get("scenarios", []):
            if not isinstance(entry, str):
                continue
            scenario_refs.update(SF_RE.findall(entry))
        for sid in scenario_refs:
            if sid not in scenario_index:
                errors.append(f"gate {gid}: unknown scenario {sid}")
        gate_states[gid] = gate.get("maturity", "L0")

    if ledgers is not None:
        for key, ledger in ledgers.items():
            if ledger != assets[key]:
                errors.append(f"mirror mismatch: B/assets/evcsp/business/{FILES[key]} != docs ledger {LEDGER_FILES[key]}")

    summary = {
        "interfaces": len(interfaces),
        "scenarios": len(scenarios),
        "rules": len(rules),
        "gates": len(gates),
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
    if gate.get("enforcement", gate.get("executionPolicy", "observe")) == "block":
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
    assets = load_assets(args.assets)
    ledgers = None if args.no_mirror else load_ledgers(args.ledgers)
    errors, summary = validate_assets(assets, ledgers)
    for error in errors:
        print("ERROR:", error)
    print(json.dumps({"valid": not errors, "summary": summary}, ensure_ascii=False, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
