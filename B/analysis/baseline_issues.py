"""Grandfathered baseline issue ledger: suppress known violations, block new ones."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

DEFAULT_LEDGER = Path(__file__).resolve().parents[1] / "assets/evcsp/business/baseline-issues.json"
VIOLATION_STATES = {"BLOCK", "HIT", "FINDING", "VIOLATION"}


class BaselineError(ValueError):
    pass


def finding_fingerprint(finding: Mapping[str, Any]) -> str:
    """Stable identity: rule + file + symbol; line numbers intentionally excluded to survive shifts."""
    parts = {
        "ruleId": finding.get("ruleId", ""),
        "file": finding.get("file", finding.get("sourcePath", "")),
        "symbol": finding.get("symbol", finding.get("method", "")),
    }
    if not parts["ruleId"] or not (parts["file"] or parts["symbol"]):
        raise BaselineError("INCOMPLETE_FINDING_IDENTITY")
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def load_ledger(path: Path = DEFAULT_LEDGER) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def baseline_fingerprints(ledger: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for issue in ledger.get("issues", []):
        fingerprint = issue.get("fingerprint")
        if not fingerprint:
            fingerprint = finding_fingerprint(issue)
        index[fingerprint] = issue
    return index


def evaluate(findings: list[Mapping[str, Any]], ledger: Mapping[str, Any]) -> dict[str, Any]:
    """Split findings into baseline-suppressed and new/expanded violations.

    Any non-baseline violation (including a new site for a known rule) blocks;
    known baseline sites are reported separately and never silently hidden.
    """
    known = baseline_fingerprints(ledger)
    suppressed, new = [], []
    for finding in findings:
        status = finding.get("status")
        if status is not None and status not in VIOLATION_STATES:
            continue
        try:
            fingerprint = finding_fingerprint(finding)
        except BaselineError:
            new.append({"finding": dict(finding), "reason": "UNIDENTIFIABLE_FINDING"})
            continue
        if fingerprint in known:
            suppressed.append({"finding": dict(finding), "fingerprint": fingerprint,
                               "baseline": known[fingerprint].get("ruleId")})
        else:
            new.append({"finding": dict(finding), "fingerprint": fingerprint, "reason": "NEW_OR_EXPANDED"})
    return {
        "verdict": "BLOCK" if new else "PASS",
        "new": new,
        "suppressed": suppressed,
        "baselineRuleCount": len(ledger.get("issues", [])),
        "policy": ledger.get("policy", ""),
    }
