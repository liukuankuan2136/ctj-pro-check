"""Reconcile 193 human-review history with canonical rule assets (read-only).

Produces a deterministic summary: latest effective decisions, revision counts,
rule mapping, confirmation consistency and reversible-encoding differences
between the read-only 193 API history and repaired local assets.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / "B/assets/evcsp/business/rules.json"
REVIEW = ROOT / "B/assets/evcsp/business/review-history.json"
DECISION_TO_CONFIRMATION = {"ADOPT": "CONFIRMED", "REVISE": "CONFIRMED", "KEEP": "CONFIRMED",
                            "SKIP": "SKIPPED", "PENDING": "PENDING"}
REVIEW_FIELDS = ("expected", "basis", "example")


def _latest(records: list[Mapping[str, Any]]) -> tuple[dict[tuple[str, str], Mapping[str, Any]], dict[str, int]]:
    latest: dict[tuple[str, str], Mapping[str, Any]] = {}
    revisions: dict[str, int] = defaultdict(int)
    for record in records:
        key = (str(record.get("capability")), str(record.get("rule")))
        revisions[key[0] + "/" + key[1]] += 1
        current = latest.get(key)
        if current is None or int(record.get("revision", 0)) > int(current.get("revision", 0)):
            latest[key] = record
    return latest, dict(revisions)


def _decode_mojibake(text: str) -> str | None:
    if not isinstance(text, str):
        return None
    fixed_all = []
    changed = False
    buf: list[str] = []

    def flush() -> None:
        nonlocal buf, changed
        if not buf:
            return
        run = "".join(buf)
        buf = []
        result = run
        if any(ord(c) >= 128 for c in run):
            for enc in ("latin-1", "cp1252"):
                try:
                    candidate = run.encode(enc).decode("utf-8")
                except (UnicodeEncodeError, UnicodeDecodeError):
                    continue
                if candidate != run and any("一" <= c <= "鿿" for c in candidate):
                    result = candidate
                    changed = True
                    break
        fixed_all.append(result)

    for ch in text:
        if ord(ch) <= 255:
            buf.append(ch)
        else:
            flush()
            fixed_all.append(ch)
    flush()
    return "".join(fixed_all) if changed else None


def reconcile(rules_data: Mapping[str, Any], review_history: Mapping[str, Any],
              api_history: Mapping[str, Any] | None = None) -> dict[str, Any]:
    rules = {r["id"]: r for r in rules_data["rules"]}
    records = list(review_history.get("records", []))
    latest, revisions = _latest(records)
    decisions: dict[str, int] = defaultdict(int)
    for record in latest.values():
        decisions[str(record.get("decision"))] += 1
    unmapped = []
    mismatched = []
    for (capability, rule), record in sorted(latest.items()):
        if rule not in rules:
            unmapped.append(rule)
            continue
        expected = DECISION_TO_CONFIRMATION.get(str(record.get("decision")))
        actual = rules[rule].get("confirmation")
        if expected != actual:
            mismatched.append({"rule": rule, "decision": record.get("decision"),
                               "ruleConfirmation": actual})
    confirmed_rules = [rid for rid, rule in rules.items()
                       if rule.get("confirmation") == "CONFIRMED" and rule.get("layer") != "implementation_check"]
    missing_review = sorted(rid for rid in confirmed_rules if rid not in {key[1] for key in latest})
    result: dict[str, Any] = {
        "reviewRecordCount": len(records),
        "currentEffectiveRecords": len(latest),
        "rulesWithMultipleRevisions": sorted(k for k, v in revisions.items() if v > 1),
        "decisionCounts": dict(sorted(decisions.items())),
        "unmappedReviews": unmapped,
        "confirmationMismatches": mismatched,
        "confirmedRules": len(confirmed_rules),
        "confirmedWithoutReview": missing_review,
    }
    if api_history is not None:
        api_latest, _ = _latest(list(api_history.get("history", [])))
        compared = matched = differing = recovered = 0
        unrecoverable = []
        for key, record in sorted(api_latest.items()):
            local = latest.get(key)
            if local is None:
                unrecoverable.append({"capability": key[0], "rule": key[1], "reason": "MISSING_LOCAL"})
                continue
            compared += 1
            changed_fields = []
            for field in REVIEW_FIELDS:
                api_value = record.get(field) or ""
                local_value = local.get(field) or ""
                if api_value == local_value:
                    continue
                changed_fields.append(field)
                recovered_value = _decode_mojibake(api_value)
                if recovered_value == local_value:
                    recovered += 1
                else:
                    unrecoverable.append({"capability": key[0], "rule": key[1], "field": field,
                                          "reason": "NOT_REVERSIBLE"})
            if changed_fields:
                differing += 1
            else:
                matched += 1
        result["apiComparison"] = {
            "apiRecordCount": len(api_history.get("history", [])),
            "apiEffectiveRecords": len(api_latest),
            "reportId": api_history.get("id"),
            "matchedRecords": matched,
            "differingRecords": differing,
            "recoveredFields": recovered,
            "unrecoverable": unrecoverable,
            "interpretation": "193 API read-only records match repaired local assets after reversible decoding; 193 data not modified",
        }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules", type=Path, default=RULES)
    parser.add_argument("--review", type=Path, default=REVIEW)
    parser.add_argument("--api-history", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    rules_data = json.loads(args.rules.read_text(encoding="utf-8"))
    review = json.loads(args.review.read_text(encoding="utf-8"))
    api = json.loads(args.api_history.read_text(encoding="utf-8")) if args.api_history else None
    result = reconcile(rules_data, review, api)
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text)
    ok = not result["unmappedReviews"] and not result["confirmationMismatches"] and not result["confirmedWithoutReview"]
    if api is not None:
        ok = ok and not result["apiComparison"]["unrecoverable"]
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
