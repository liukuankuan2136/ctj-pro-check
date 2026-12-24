"""Merge source-monitoring, call-graph, knowledge-baseline and rule-dependency hits.

Outputs a review/selection chain (change -> rule -> capability -> gate -> scenario ->
evidence requirement -> verdict hint). Static association is never treated as execution
evidence; missing artifacts, unmapped changes and missing executors are reported separately.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import knowledge_baseline, release_manifest

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASELINE = ROOT / "B/assets/evcsp/business/g03-knowledge-baseline.json"
DEFAULT_RULES = ROOT / "B/assets/evcsp/business/rules.json"
DEFAULT_GATES = ROOT / "B/assets/evcsp/business/gates.json"
DEFAULT_SCENARIOS = ROOT / "B/assets/evcsp/business/g03-scenarios.json"
EXECUTORS = {"G03": "g03_gate"}


def _load(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _match_baseline_method(signature_or_name: str, baseline: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Match a bytecode/call-graph signature or method name to baseline method entries."""
    text = str(signature_or_name)
    matches = []
    for file_entry in baseline.get("files", []):
        for method in file_entry.get("methods", []):
            signature = method.get("signature", "")
            if text == signature or text.endswith("#" + signature) or text.endswith("." + signature) or signature.startswith(text + "(") or signature.rsplit("(", 1)[0] == text:
                matches.append(method)
            elif "." + method.get("name", "") + "(" in text and signature.rsplit("#", 1)[-1].split("(")[0] in text:
                matches.append(method)
            elif text == method.get("name"):
                matches.append(method)
    # dedupe by signature+digest
    unique = {(m.get("signature"), m.get("digest")): m for m in matches}
    return list(unique.values())


def _scenario_index(scenarios: Mapping[str, Any]) -> dict[str, Any]:
    cases = {c.get("id"): c for c in scenarios.get("cases", []) if isinstance(c, dict)}
    channels = {c.get("id"): c for c in scenarios.get("channelScenarios", []) if isinstance(c, dict)}
    return {"cases": cases, "channels": channels}


def select(*, repo: Path | None = None, base: str | None = None, head: str | None = None,
           baseline_path: Path = DEFAULT_BASELINE, rules_path: Path = DEFAULT_RULES,
           gates_path: Path = DEFAULT_GATES, scenarios_path: Path = DEFAULT_SCENARIOS,
           source_alerts: Iterable[str] | None = None,
           graph_paths: Iterable[Mapping[str, Any]] | None = None,
           artifacts_present: bool | None = None,
           changed_methods: Iterable[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    baseline = _load(baseline_path)
    rules = {r["id"]: r for r in _load(rules_path).get("rules", [])}
    gates = {g["id"]: g for g in _load(gates_path).get("gates", [])}
    scenarios_info = _scenario_index(_load(scenarios_path)) if Path(scenarios_path).is_file() else {"cases": {}, "channels": {}}
    gaps: list[str] = []
    reasons_by_key: dict[tuple[str, str, str], set[str]] = {}
    change_records: list[dict[str, Any]] = []

    def add_hit(bindings: Mapping[str, Any], reason: str, change: Mapping[str, Any]) -> bool:
        matched = False
        rules_list = list(bindings.get("rules") or [])
        interfaces = set(bindings.get("interfaces") or [])
        gates_list = list(bindings.get("gates") or [])
        scenarios = list(bindings.get("scenarios") or [])
        for rid in rules_list:
            rule = rules.get(rid)
            if not rule:
                gaps.append("NO_MAPPING:" + str(rid))
                continue
            matched = True
            r_interfaces = list(dict.fromkeys(interfaces | set(rule.get("interfaces") or [])))
            r_gates = list(dict.fromkeys(gates_list)) or [gid for gid, g in gates.items() if rid in (g.get("rules") or [])]
            r_scenarios = list(dict.fromkeys(scenarios)) or [s for s in (rule.get("scenarios") or [])]
            for gid in r_gates:
                gate = gates.get(gid)
                gate_scenarios = list(scenarios)
                if gate:
                    for entry in gate.get("scenarios", []):
                        if isinstance(entry, str):
                            import re
                            gate_scenarios.extend(re.findall(r"SF\d{4}", entry))
                    # include G03 executable scenario ids whose decision row references the rule basis
                    gate_scenarios.extend(list(scenarios_info["cases"].keys()) if gid == "G03" else [])
                gate_scenarios = list(dict.fromkeys(gate_scenarios or r_scenarios))
                if not gate_scenarios:
                    key = (rid, gid, "")
                    reasons_by_key.setdefault(key, set()).add(reason)
                for sid in gate_scenarios:
                    key = (rid, gid, sid)
                    reasons_by_key.setdefault(key, set()).add(reason)
                if gid not in EXECUTORS:
                    gaps.append("NO_EXECUTOR:" + gid)
            if not r_gates:
                gaps.append("NO_GATE:" + rid)
        return matched

    compare_result = None
    if repo and base and head:
        compare_result = knowledge_baseline.compare(baseline_path, Path(repo), base, head)
        for group in ("changed", "missing", "renamed", "unparseable", "noBaseline"):
            for item in compare_result.get("classifications", {}).get(group, []):
                entry = {"kind": group, "path": item.get("path"), "reason": item.get("reason"),
                         "precision": item.get("precision"), "methods": []}
                if group == "changed":
                    for bucket in ("changedMethods", "removedMethods", "addedMethods"):
                        for method in item.get(bucket, []):
                            m = {"signature": method.get("signature"), "reason": method.get("reason"),
                                 "bindings": method.get("bindings") or {}}
                            entry["methods"].append(m)
                            hit = add_hit(m["bindings"], f"{item.get('reason') or method.get('reason')}:{item.get('path')}:{method.get('signature')}",
                                          {"path": item.get("path"), "signature": method.get("signature")})
                            if not hit:
                                gaps.append("NO_MAPPING:" + str(item.get("path")) + ":" + str(method.get("signature")))
                    if not entry["methods"]:
                        hit = add_hit(item.get("bindings") or item.get("fileBindings") or {},
                                      f"FILE_CHANGED:{item.get('path')}", {"path": item.get("path")})
                        if not hit:
                            gaps.append("NO_MAPPING:" + str(item.get("path")))
                elif group in {"missing", "renamed", "unparseable", "noBaseline"}:
                    bindings = item.get("bindings") or item.get("fileBindings") or {}
                    # For missing/renamed baseline entries we use the baseline file bindings.
                    if not bindings:
                        baseline_file = next((f for f in baseline.get("files", []) if f.get("path") == item.get("path")), None)
                        if baseline_file:
                            bindings = baseline_file.get("fileBindings", {})
                    hit = add_hit(bindings, f"{item.get('reason') or group.upper()}:{item.get('path')}", {"path": item.get("path")})
                    if not hit:
                        gaps.append("NO_MAPPING:" + str(item.get("path")))
                change_records.append(entry)

    if changed_methods:
        for item in changed_methods:
            bindings = item.get("bindings") or {}
            signature = item.get("signature")
            reason = item.get("reason", "EXPLICIT_CHANGE") + ":" + str(signature)
            if not bindings and signature:
                for method in _match_baseline_method(str(signature), baseline):
                    bindings = method.get("bindings") or bindings
                    break
            if not bindings:
                gaps.append("NO_MAPPING:" + str(signature))
                continue
            hit = add_hit(bindings, reason, item)
            if not hit:
                gaps.append("NO_MAPPING:" + str(signature))
            change_records.append({"kind": "method", "path": item.get("path"), "reason": reason,
                                   "signature": signature, "methods": [{"signature": signature, "bindings": bindings}]})

    for signature in graph_paths or []:
        sig = signature.get("path") if isinstance(signature, Mapping) else signature
        sigs = sig if isinstance(sig, list) else [sig]
        method_name = str(sigs[-1]) if sigs else ""
        methods = _match_baseline_method(method_name, baseline)
        if not methods:
            gaps.append("NO_MAPPING_GRAPH:" + method_name[:120])
            continue
        for method in methods:
            reason = "CALL_GRAPH_HIT:" + str(method.get("signature"))
            if not add_hit(method.get("bindings") or {}, reason, {"signature": method.get("signature")}):
                gaps.append("NO_MAPPING_GRAPH:" + str(method.get("signature")))
            change_records.append({"kind": "graph", "path": method.get("signature"), "reason": reason,
                                   "signature": method.get("signature"),
                                   "methods": [{"signature": method.get("signature"), "bindings": method.get("bindings") or {}}]})

    for alert in source_alerts or []:
        rid = str(alert)
        if rid in rules:
            reason = "SOURCE_ALERT:" + rid
            rule = rules[rid]
            add_hit({"rules": [rid], "interfaces": rule.get("interfaces") or [],
                     "gates": [], "scenarios": []}, reason, {"sourceAlert": rid})
            change_records.append({"kind": "source_alert", "reason": reason, "rule": rid})
        elif rid in gates:
            reason = "SOURCE_ALERT_GATE:" + rid
            for rule_id in gates[rid].get("rules") or []:
                if rule_id in rules:
                    add_hit({"rules": [rule_id], "gates": [rid], "interfaces": [], "scenarios": []}, reason, {"sourceAlert": rid})
            change_records.append({"kind": "source_alert", "reason": reason, "gate": rid})
        else:
            gaps.append("NO_MAPPING_ALERT:" + rid)

    if artifacts_present is False or (artifacts_present is None and not graph_paths):
        gaps.append("MISSING_ARTIFACT")
    selected = []
    for (rid, gid, sid), reasons in sorted(reasons_by_key.items()):
        rule = rules.get(rid, {})
        gate = gates.get(gid, {})
        scenario_case = scenarios_info["cases"].get(sid) or {}
        channel = scenario_case.get("channel", "EXTERNAL_NON_COLLECT")
        annotation = None
        if channel == "COLLECT" or scenario_case.get("externalReachable") is False:
            annotation = {"simulationOnly": True, "externalEntryReachable": False,
                          "simulationMode": scenario_case.get("simulationMode", "COLLECT_CONTEXT_INJECTION"),
                          "note": "collect branch simulated via context injection; not current external product entry evidence"}
        if gid == "G03" and "STATE-008" in (rid,):
            annotation = annotation or {"simulationScope": "collect/unlink branch modeled in simulation; current external entry is non-collect only"}
        selected.append({
            "rule": rid,
            "ruleConfirmation": rule.get("confirmation"),
            "capability": rule.get("interfaces") or [],
            "gate": gid,
            "gateName": gate.get("name"),
            "scenario": sid,
            "evidenceRequired": rule.get("evidenceRequirement") or gate.get("evidence") or [],
            "executor": EXECUTORS.get(gid),
            "reasons": sorted(reasons),
            "staticAssociationOnly": True,
            "executionEvidence": False,
            "verdictHint": "REQUIRES_EXECUTION_EVIDENCE",
            "annotation": annotation,
        })
    gaps = sorted(set(gaps))
    verdict = "BLOCK" if False else ("INCOMPLETE" if gaps and not selected else "REVIEW" if selected else ("INCOMPLETE" if gaps else "PASS"))
    return {
        "status": "SELECTED" if selected else ("NO_MATCH" if not gaps else "INCOMPLETE"),
        "verdict": verdict,
        "staticAssociationOnly": True,
        "requiresExecutionEvidence": bool(selected),
        "note": "static selection only; not real execution evidence; digest changes trigger review/selection only",
        "baselineCompare": compare_result,
        "changes": change_records,
        "selected": selected,
        "gaps": gaps,
        "collectSimulationAnnotations": [
            {"scenario": c.get("id"), "title": c.get("title"), "externalReachable": c.get("externalReachable"),
             "simulationReachable": c.get("simulationReachable"), "simulationMode": c.get("simulationMode"),
             "coverageGap": c.get("coverageGap")}
            for c in _load(scenarios_path).get("channelScenarios", [])
            if c.get("externalReachable") is False
        ] if Path(scenarios_path).is_file() else [],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path)
    parser.add_argument("--base")
    parser.add_argument("--head")
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--rules", type=Path, default=DEFAULT_RULES)
    parser.add_argument("--gates", type=Path, default=DEFAULT_GATES)
    parser.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS)
    parser.add_argument("--source-alerts", type=Path)
    parser.add_argument("--graph-paths", type=Path)
    parser.add_argument("--artifacts-present", choices=["true", "false"])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    alerts = _load(args.source_alerts) if args.source_alerts else None
    graph = _load(args.graph_paths) if args.graph_paths else None
    artifacts = None if args.artifacts_present is None else args.artifacts_present == "true"
    result = select(repo=args.repo, base=args.base, head=args.head, baseline_path=args.baseline,
                    rules_path=args.rules, gates_path=args.gates, scenarios_path=args.scenarios,
                    source_alerts=alerts, graph_paths=graph, artifacts_present=artifacts)
    text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0 if result["status"] in {"SELECTED", "NO_MATCH"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
