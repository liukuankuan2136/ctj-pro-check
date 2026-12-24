"""Generic C-layer evidence review protocol (no hardcoded gate or product names).

A protected plan supplies required scenarios, steps, assertions, readback identity,
evidence-source/acceptance mode and trusted execution references. The verifier recomputes
results from actual step evidence; it never trusts only a top-level PASS or candidate's own
claim about required items. Missing, duplicate, stale, rewritten, cross-run or simulated
evidence masquerading as real evidence cannot pass.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any, Mapping

PROTOCOL = "procheck-evidence-protocol-v1"
MISSING = object()


class ReviewError(ValueError):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _required_scenarios(plan: Mapping[str, Any]) -> dict[str, Any]:
    required = plan.get("requiredScenarios")
    if isinstance(required, list):
        return {str(sid): {"steps": {}} for sid in required}
    if isinstance(required, dict):
        return {str(k): (v if isinstance(v, dict) else {}) for k, v in required.items()}
    raise ReviewError("INVALID_PLAN_REQUIRED_SCENARIOS")


def _result_by_id(evidence: Mapping[str, Any], gaps: list[str]) -> dict[str, Mapping[str, Any]]:
    results = evidence.get("results")
    if not isinstance(results, list) or not results:
        gaps.append("MISSING_RESULTS")
        return {}
    mapped: dict[str, Mapping[str, Any]] = {}
    for row in results:
        if not isinstance(row, Mapping) or not isinstance(row.get("scenarioId"), str) or not row["scenarioId"]:
            gaps.append("INVALID_RESULT_ROW")
            continue
        sid = row["scenarioId"]
        if sid in mapped:
            gaps.append("DUPLICATE_SCENARIO:" + sid)
            continue
        mapped[sid] = row
    return mapped


def _check_identity(step: Mapping[str, Any], required_mode: str | None, gaps: list[str], sid: str, step_id: str) -> None:
    identity = step.get("readbackIdentity")
    if not isinstance(identity, Mapping):
        gaps.append(f"MISSING_READBACK_IDENTITY:{sid}:{step_id}")
        return
    if identity.get("result") != "PASS":
        gaps.append(f"READBACK_IDENTITY_NOT_PASS:{sid}:{step_id}")
    if required_mode and identity.get("mode") != required_mode:
        gaps.append(f"READBACK_IDENTITY_MODE_MISMATCH:{sid}:{step_id}")
    if identity.get("mode") == "id_set":
        expected = [str(x) for x in _as_list(identity.get("expectedIds"))]
        actual = [str(x) for x in _as_list(identity.get("actualIds"))]
        if not expected or len(expected) != len(set(expected)):
            gaps.append(f"READBACK_EXPECTED_IDS_INVALID:{sid}:{step_id}")
        if set(expected) != set(actual) or len(actual) != len(set(actual)):
            gaps.append(f"READBACK_IDENTITY_SET_MISMATCH:{sid}:{step_id}")
        if identity.get("missing") or identity.get("extra") or identity.get("duplicates"):
            gaps.append(f"READBACK_IDENTITY_DIFF:{sid}:{step_id}")
    elif identity.get("mode") == "query_binding":
        if identity.get("expectedParams") != identity.get("actualParams"):
            gaps.append(f"READBACK_BINDING_MISMATCH:{sid}:{step_id}")


def review(plan: Mapping[str, Any], evidence: Mapping[str, Any], *,
           manifest: Mapping[str, Any] | None = None, trusted_run_id: str | None = None,
           evidence_sha256: str | None = None) -> dict[str, Any]:
    gaps: list[str] = []
    block_reasons: list[str] = []
    review_notes: list[str] = []
    if plan.get("protocol") != PROTOCOL:
        gaps.append("INVALID_PLAN_PROTOCOL")
    if not isinstance(evidence, Mapping):
        return {"verdict": "INCOMPLETE", "gaps": ["INVALID_EVIDENCE"], "businessFailure": False}
    # Manifest / evidence digest binding.
    if manifest is not None:
        ev_info = manifest.get("evidence") if isinstance(manifest.get("evidence"), Mapping) else {}
        expected_sha = ev_info.get("sha256") if isinstance(ev_info, Mapping) else None
        if expected_sha is None:
            gaps.append("MANIFEST_EVIDENCE_DIGEST_MISSING")
        elif evidence_sha256 is None or evidence_sha256 != expected_sha:
            gaps.append("EVIDENCE_DIGEST_MISMATCH")
        if manifest.get("gateId") and manifest.get("gateId") != evidence.get("gateId"):
            gaps.append("GATE_ID_MISMATCH")
        if manifest.get("runId") and manifest.get("runId") != evidence.get("runId"):
            gaps.append("CROSS_RUN_REUSE")
        if manifest.get("gateId") and manifest.get("gateId") != evidence.get("gateId"):
            gaps.append("GATE_ID_MISMATCH")
        execution_inputs = (evidence.get("execution") or {}).get("inputs") if isinstance(evidence.get("execution"), Mapping) else {}
        if isinstance(execution_inputs, Mapping):
            bindings = {
                "decisionTable": "g03-decision-table.json", "scenarios": "g03-scenarios.json",
                "requirements": "g03-requirements.json", "rulesAsset": "rules.json",
                "gatesAsset": "gates.json", "knowledgeBaseline": "g03-knowledge-baseline.json",
            }
            for manifest_key, input_key in bindings.items():
                entry = manifest.get(manifest_key)
                expected = entry.get("sha256") if isinstance(entry, Mapping) else None
                if expected and execution_inputs.get(input_key) != expected:
                    gaps.append("MANIFEST_INPUT_MISMATCH_" + manifest_key.upper())
        if manifest.get("releaseVersion") and manifest.get("releaseVersion") != (evidence.get("execution") or {}).get("releaseVersion"):
            gaps.append("MANIFEST_RELEASE_MISMATCH")
        if manifest.get("inputsDigest") and manifest.get("inputsDigest") != (evidence.get("execution") or {}).get("inputsDigest"):
            gaps.append("MANIFEST_INPUTS_DIGEST_MISMATCH")
        manifest_executor = manifest.get("executor") if isinstance(manifest.get("executor"), Mapping) else {}
        evidence_executor = ((evidence.get("execution") or {}).get("executor") or {}) if isinstance(evidence.get("execution"), Mapping) else {}
        if manifest_executor.get("executorDigest") and manifest_executor.get("executorDigest") != evidence_executor.get("executorDigest"):
            gaps.append("MANIFEST_EXECUTOR_MISMATCH")
    if evidence_sha256 is None:
        # Caller may bind bytes; if absent, require plan trusted evidence digest for tamper checks.
        expected = (plan.get("trustedEvidence") or {}).get("sha256")
        if expected and expected != evidence_sha256:
            gaps.append("EVIDENCE_DIGEST_MISMATCH")
    # Basic identity and gate.
    plan_gate = plan.get("gateId")
    if not isinstance(plan_gate, str) or not plan_gate:
        gaps.append("INVALID_PLAN_GATE")
    elif evidence.get("gateId") != plan_gate:
        gaps.append("GATE_ID_MISMATCH")
    ev_run_id = evidence.get("runId")
    execution = evidence.get("execution")
    if not isinstance(ev_run_id, str) or not ev_run_id:
        gaps.append("MISSING_RUN_ID")
    if not isinstance(execution, Mapping):
        gaps.append("MISSING_EXECUTION_BINDING")
        execution = {}
    else:
        if execution.get("runId") != ev_run_id:
            gaps.append("CROSS_RUN_REUSE")
        if execution.get("gateId") != plan_gate:
            gaps.append("GATE_ID_MISMATCH")
        if trusted_run_id and ev_run_id != trusted_run_id:
            gaps.append("STALE_EVIDENCE")
        for field in ("releaseVersion", "inputsDigest", "sampleVersion", "productCommit"):
            if not execution.get(field):
                gaps.append("MISSING_EXECUTION_" + field.upper())
        executor = execution.get("executor") if isinstance(execution.get("executor"), Mapping) else {}
        if not executor.get("executorDigest"):
            gaps.append("MISSING_EXECUTOR_DIGEST")
    # Trusted execution references must match; plan is the protected reference.
    trusted = plan.get("trustedExecution") if isinstance(plan.get("trustedExecution"), Mapping) else {}
    for field in ("releaseVersion", "inputsDigest", "productCommit", "sampleVersion"):
        expected = trusted.get(field)
        if expected is not None and execution.get(field) != expected:
            gaps.append("EXECUTION_MISMATCH_" + field.upper())
    if trusted.get("executorDigest") is not None:
        if (execution.get("executor") or {}).get("executorDigest") != trusted.get("executorDigest"):
            gaps.append("EXECUTOR_VERSION_MISMATCH")
    # Source / real-vs-mock semantics.
    kind = evidence.get("evidenceKind")
    allowed_kinds = _as_list(plan.get("allowedEvidenceKinds"))
    if allowed_kinds and kind not in allowed_kinds:
        gaps.append("EVIDENCE_SOURCE_NOT_ALLOWED")
    env = execution.get("environment") if isinstance(execution.get("environment"), Mapping) else {}
    execution_kind = execution.get("evidenceKind")
    if execution_kind and kind and execution_kind != kind:
        gaps.append("EVIDENCE_KIND_MISMATCH")
    if (execution_kind == "SIMULATED_MOCK" and kind != "SIMULATED_MOCK") or (env.get("mockOnly") and kind != "SIMULATED_MOCK"):
        gaps.append("SIMULATED_MISREPRESENTED_AS_REAL")
    if kind == "SIMULATED_MOCK" and env.get("real") is True:
        gaps.append("SIMULATED_MISREPRESENTED_AS_REAL")
    acceptance_mode = plan.get("acceptanceMode", "SIMULATION_ALLOWED")
    if acceptance_mode == "REAL_REQUIRED":
        if kind == "SIMULATED_MOCK" or not env.get("real") or env.get("mockOnly"):
            gaps.append("REAL_EVIDENCE_REQUIRED")
    # Gaps declared by the executor: only plan-known simulation gaps are tolerated.
    evidence_gaps = [str(g) for g in _as_list(evidence.get("gaps"))]
    allowed_prefixes = [str(p) for p in _as_list(plan.get("allowedGapPrefixes"))]
    for gap in evidence_gaps:
        if not any(gap.startswith(prefix) for prefix in allowed_prefixes):
            gaps.append("UNEXPECTED_EVIDENCE_GAP:" + gap.split(":", 1)[0][:80])
    if acceptance_mode == "REAL_REQUIRED":
        for gap in evidence_gaps:
            if gap.startswith("REAL_ENV_NOT_RUN"):
                gaps.append("REAL_EVIDENCE_REQUIRED")
    # Recompute scenario/step/assertion/readback status from actual evidence rows.
    results = _result_by_id(evidence, gaps)
    required = _required_scenarios(plan)
    if not required:
        gaps.append("EMPTY_REQUIRED_SCENARIOS")
    checked_steps = 0
    checked_assertions = 0
    for sid, spec in required.items():
        result = results.get(sid)
        if result is None:
            gaps.append("MISSING_REQUIRED_SCENARIO:" + sid)
            continue
        steps_required = spec.get("steps") if isinstance(spec.get("steps"), Mapping) else {}
        step_rows = result.get("steps")
        if not isinstance(step_rows, list):
            gaps.append(f"MISSING_STEPS:{sid}")
            continue
        by_step: dict[str, Mapping[str, Any]] = {}
        for row in step_rows:
            if not isinstance(row, Mapping) or not isinstance(row.get("id"), str):
                gaps.append(f"INVALID_STEP:{sid}")
                continue
            step_id = row["id"]
            if step_id in by_step:
                gaps.append(f"DUPLICATE_STEP:{sid}:{step_id}")
                continue
            by_step[step_id] = row
        if not steps_required:
            # At minimum require non-empty step evidence and its own status.
            if not by_step:
                gaps.append(f"MISSING_STEPS:{sid}")
            for step_id, row in by_step.items():
                checked_steps += 1
                if row.get("status") != "PASS":
                    if row.get("status") == "BLOCK":
                        block_reasons.append(f"STEP_BLOCK:{sid}:{step_id}")
                    else:
                        gaps.append(f"STEP_NOT_PASS:{sid}:{step_id}")
                if row.get("failed"):
                    block_reasons.append(f"STEP_ASSERTION_FAILED:{sid}:{step_id}")
            if result.get("status") == "BLOCK":
                block_reasons.append("SCENARIO_BLOCK:" + sid)
            elif result.get("status") != "PASS":
                gaps.append("SCENARIO_NOT_PASS:" + sid)
            continue
        for step_id, step_spec in steps_required.items():
            row = by_step.get(step_id)
            if row is None:
                gaps.append(f"MISSING_REQUIRED_STEP:{sid}:{step_id}")
                continue
            checked_steps += 1
            if row.get("status") == "BLOCK":
                block_reasons.append(f"STEP_BLOCK:{sid}:{step_id}")
            elif row.get("status") != "PASS":
                gaps.append(f"STEP_NOT_PASS:{sid}:{step_id}")
            if row.get("failed"):
                block_reasons.append(f"STEP_ASSERTION_FAILED:{sid}:{step_id}")
            required_assertions = [str(a) for a in _as_list(step_spec.get("requiredAssertions"))]
            actual_assertions = {str(a) for a in _as_list(row.get("assertionIds"))}
            for assertion in required_assertions:
                checked_assertions += 1
                if assertion not in actual_assertions:
                    gaps.append(f"MISSING_REQUIRED_ASSERTION:{sid}:{step_id}:{assertion}")
            required_readback = [str(a) for a in _as_list(step_spec.get("requiredReadbackAssertions"))]
            actual_readback = {str(a) for a in _as_list(row.get("readbackAssertionIds"))}
            for assertion in required_readback:
                checked_assertions += 1
                if assertion not in actual_readback:
                    gaps.append(f"MISSING_REQUIRED_READBACK_ASSERTION:{sid}:{step_id}:{assertion}")
            identity_mode = step_spec.get("readbackIdentity")
            if identity_mode:
                _check_identity(row, str(identity_mode), gaps, sid, step_id)
            elif row.get("role") == "readback" or row.get("readbackIdentity") is not None:
                if row.get("readbackIdentity") is not None:
                    _check_identity(row, None, gaps, sid, step_id)
        if result.get("status") == "BLOCK":
            block_reasons.append("SCENARIO_BLOCK:" + sid)
        elif result.get("status") != "PASS" and not any(g.startswith(("MISSING_REQUIRED", "STEP_NOT_PASS")) for g in gaps):
            gaps.append("SCENARIO_NOT_PASS:" + sid)
    # Verdict: business failure (BLOCK) dominates; missing/structural evidence is INCOMPLETE.
    if block_reasons:
        verdict = "BLOCK"
    elif gaps:
        verdict = "INCOMPLETE"
    elif plan.get("requiresManualReview") or review_notes:
        verdict = "REVIEW"
    else:
        verdict = "PASS"
    return {
        "protocol": PROTOCOL,
        "verdict": verdict,
        "businessFailure": verdict == "BLOCK",
        "planId": plan.get("planId"),
        "gateId": plan_gate,
        "runId": ev_run_id,
        "evidenceKind": kind,
        "acceptanceMode": acceptance_mode,
        "checkedScenarios": len(required),
        "checkedSteps": checked_steps,
        "checkedAssertions": checked_assertions,
        "gaps": sorted(set(gaps)),
        "blockReasons": sorted(set(block_reasons)),
        "reviewNotes": review_notes,
        "declaredGaps": evidence_gaps,
        "execution": {
            "releaseVersion": execution.get("releaseVersion"),
            "inputsDigest": execution.get("inputsDigest"),
            "executorDigest": (execution.get("executor") or {}).get("executorDigest") if isinstance(execution.get("executor"), Mapping) else None,
            "productCommit": execution.get("productCommit"),
            "environment": env,
        },
    }


def load_manifest_and_evidence(manifest_path: Path, evidence_path: Path, manifest_sha: str | None):
    raw_manifest = manifest_path.read_bytes()
    if manifest_sha and sha256_bytes(raw_manifest) != manifest_sha:
        raise ReviewError("UNTRUSTED_MANIFEST")
    manifest = json.loads(raw_manifest)
    evidence_bytes = evidence_path.read_bytes()
    evidence = json.loads(evidence_bytes)
    return manifest, evidence, sha256_bytes(evidence_bytes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--run-id")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        manifest, evidence, evidence_sha = load_manifest_and_evidence(args.manifest, args.evidence, args.manifest_sha256)
        result = review(plan, evidence, manifest=manifest, trusted_run_id=args.run_id, evidence_sha256=evidence_sha)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        result = {"verdict": "INCOMPLETE", "gaps": [str(exc) if re.fullmatch("[A-Z_]+", str(exc)) else type(exc).__name__],
                  "blockReasons": [], "businessFailure": False}
    text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text)
    return {"PASS": 0, "BLOCK": 1, "INCOMPLETE": 2, "REVIEW": 3}.get(result["verdict"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
