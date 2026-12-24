"""Minimal deterministic multi-step scenario runner (G03/G04 prototype).

Scenarios are data-only JSON: HTTP steps, variable captures from JSON responses,
assertions, optional read-only DB readback. No product classes are loaded and no
expression language is evaluated.

State semantics:
- PASS: every required step/assertion/identity proof completed and satisfied.
- BLOCK: an explicit HTTP/business/readback assertion or identity expectation was violated.
- INCOMPLETE: missing input/variable/executor/readback/assertion/evidence.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable, Mapping

from . import evcsp_client

VAR_RE = re.compile(r"\$\{([A-Za-z0-9_.-]+)\}")
ROLES = {"prepare", "business", "verify", "readback", "cleanup"}
ASSERTION_TYPES = {"httpStatus", "bodyContains", "jsonEquals", "jsonExists", "jsonNotExists",
                   "jsonContains", "jsonNotEmpty", "jsonType"}
STRONG_ASSERTION_TYPES = {"jsonEquals", "jsonExists", "jsonNotEmpty", "jsonType", "jsonContains"}
MISSING = object()


class ScenarioError(ValueError):
    pass


class ScenarioIncomplete(ScenarioError):
    pass


def _walk_recursive(node: Any, name: str, out: list[Any]) -> None:
    if isinstance(node, dict):
        if name in node:
            out.append(node[name])
        for value in node.values():
            _walk_recursive(value, name, out)
    elif isinstance(node, list):
        for item in node:
            _walk_recursive(item, name, out)


def json_path(data: Any, path: str) -> Any:
    """Small JSONPath subset: $, .key, [index], [*], ..key. Raises ScenarioError if missing."""
    if not isinstance(path, str) or not path.startswith("$"):
        raise ScenarioError("INVALID_JSON_PATH")
    rest = path[1:]
    tokens: list[tuple[str, Any]] = []
    pos = 0
    while pos < len(rest):
        if rest.startswith("..", pos):
            match = re.match(r"\.\.([A-Za-z0-9_-]+)", rest[pos:])
            if not match:
                raise ScenarioError("INVALID_JSON_PATH")
            tokens.append(("recursive", match.group(1)))
            pos += match.end()
        elif rest[pos] == ".":
            match = re.match(r"\.([A-Za-z0-9_-]+)", rest[pos:])
            if not match:
                raise ScenarioError("INVALID_JSON_PATH")
            tokens.append(("key", match.group(1)))
            pos += match.end()
        elif rest[pos] == "[":
            match = re.match(r"\[(\*|\d+|'[^']+'|\"[^\"]+\")\]", rest[pos:])
            if not match:
                raise ScenarioError("INVALID_JSON_PATH")
            raw = match.group(1)
            if raw == "*":
                tokens.append(("wildcard", None))
            else:
                key = raw[1:-1] if raw[0] in "'\"" else raw
                tokens.append(("index", int(key) if raw.isdigit() else key))
            pos += match.end()
        else:
            raise ScenarioError("INVALID_JSON_PATH")
    if path == "$":
        return data
    current: list[Any] = [data]
    for kind, arg in tokens:
        nxt: list[Any] = []
        for node in current:
            if kind == "recursive":
                _walk_recursive(node, arg, nxt)
            elif kind == "wildcard":
                if isinstance(node, list):
                    nxt.extend(node)
                elif isinstance(node, dict):
                    nxt.extend(node.values())
                else:
                    raise ScenarioError("PATH_TYPE_MISMATCH")
            elif kind == "key":
                if not isinstance(node, dict) or arg not in node:
                    raise ScenarioError("PATH_NOT_FOUND")
                nxt.append(node[arg])
            elif kind == "index":
                if isinstance(node, list) and isinstance(arg, int) and 0 <= arg < len(node):
                    nxt.append(node[arg])
                elif isinstance(node, dict) and isinstance(arg, str) and arg in node:
                    nxt.append(node[arg])
                else:
                    raise ScenarioError("PATH_NOT_FOUND")
        current = nxt
    if not current:
        raise ScenarioError("PATH_NOT_FOUND")
    return current[0] if len(current) == 1 else current


def render(value: Any, context: Mapping[str, Any]) -> Any:
    """Substitute ${var}; exact placeholder keeps original type (int/bool/list/object)."""
    if isinstance(value, str):
        match = VAR_RE.fullmatch(value)
        if match:
            name = match.group(1)
            if name not in context:
                raise ScenarioIncomplete("MISSING_VARIABLE:" + name)
            return context[name]

        def replace(m: re.Match[str]) -> str:
            name = m.group(1)
            if name not in context:
                raise ScenarioIncomplete("MISSING_VARIABLE:" + name)
            return str(context[name])

        return VAR_RE.sub(replace, value)
    if isinstance(value, list):
        return [render(item, context) for item in value]
    if isinstance(value, dict):
        return {key: render(child, context) for key, child in value.items()}
    return value


def _json_equal(left: Any, right: Any) -> bool:
    def canonical(x: Any) -> str:
        return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return canonical(left) == canonical(right)


def assertion_key(assertion: Mapping[str, Any]) -> str:
    if isinstance(assertion.get("id"), str) and assertion["id"]:
        return assertion["id"]
    return canonical_assertion(assertion)


def canonical_assertion(assertion: Mapping[str, Any]) -> str:
    return json.dumps(assertion, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def validate_assertion_config(assertion: Mapping[str, Any]) -> None:
    if not isinstance(assertion, Mapping):
        raise ScenarioIncomplete("INVALID_ASSERTION")
    kind = assertion.get("type")
    if kind not in ASSERTION_TYPES:
        raise ScenarioIncomplete("UNSUPPORTED_ASSERTION:" + str(kind))
    if kind == "httpStatus":
        expected = assertion.get("equals")
        if not isinstance(expected, int) or isinstance(expected, bool):
            raise ScenarioIncomplete("INVALID_ASSERTION:httpStatus")
        return
    if kind == "bodyContains":
        if not isinstance(assertion.get("value"), str):
            raise ScenarioIncomplete("INVALID_ASSERTION:bodyContains")
        return
    if kind in {"jsonEquals", "jsonExists", "jsonNotExists", "jsonNotEmpty", "jsonType", "jsonContains"}:
        if not isinstance(assertion.get("path"), str) or not assertion["path"].startswith("$"):
            raise ScenarioIncomplete("INVALID_ASSERTION:" + kind)
    if kind == "jsonEquals" and "equals" not in assertion:
        raise ScenarioIncomplete("INVALID_ASSERTION:jsonEquals")
    if kind == "jsonContains" and "value" not in assertion:
        raise ScenarioIncomplete("INVALID_ASSERTION:jsonContains")
    if kind == "jsonType":
        if not isinstance(assertion.get("equals"), str) or assertion["equals"] not in {"string", "number", "integer", "boolean", "object", "array", "null"}:
            raise ScenarioIncomplete("INVALID_ASSERTION:jsonType")


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    if isinstance(value, (list, dict)):
        return len(value) == 0
    return False


def check_assertion(assertion: Mapping[str, Any], status: int, raw: bytes, parsed: Any) -> tuple[bool, str]:
    validate_assertion_config(assertion)
    kind = assertion.get("type")
    prefix = str(assertion.get("id")) + ":" if assertion.get("id") else ""
    label = prefix + kind + (":" + str(assertion.get("path")) if assertion.get("path") else "")
    if kind == "httpStatus":
        return status == assertion.get("equals"), label
    if kind == "bodyContains":
        expected = str(assertion.get("value", ""))
        return expected in raw.decode("utf-8", errors="replace"), label
    if kind == "jsonEquals":
        try:
            value = json_path(parsed, assertion["path"])
        except (ScenarioError, TypeError):
            return False, label
        return _json_equal(value, assertion.get("equals")), label
    if kind == "jsonExists":
        try:
            json_path(parsed, assertion["path"])
            return True, label
        except (ScenarioError, TypeError):
            return False, label
    if kind == "jsonNotExists":
        try:
            value = json_path(parsed, assertion["path"])
        except (ScenarioError, TypeError):
            return True, label
        return value is None and assertion.get("equalsNull", False), label
    if kind == "jsonNotEmpty":
        try:
            value = json_path(parsed, assertion["path"])
        except (ScenarioError, TypeError):
            return False, label
        return not _is_empty(value), label
    if kind == "jsonType":
        try:
            value = json_path(parsed, assertion["path"])
        except (ScenarioError, TypeError):
            return False, label
        expected = assertion["equals"]
        if expected == "string":
            ok = isinstance(value, str)
        elif expected == "integer":
            ok = isinstance(value, int) and not isinstance(value, bool)
        elif expected == "number":
            ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        elif expected == "boolean":
            ok = isinstance(value, bool)
        elif expected == "object":
            ok = isinstance(value, dict)
        elif expected == "array":
            ok = isinstance(value, list)
        else:
            ok = value is None
        return ok, label
    if kind == "jsonContains":
        try:
            value = json_path(parsed, assertion["path"])
        except (ScenarioError, TypeError):
            return False, label
        expected = assertion.get("value")
        if isinstance(value, str) and isinstance(expected, str):
            return expected in value, label
        if isinstance(value, list):
            return any(_json_equal(item, expected) for item in value), label
        return False, label
    raise ScenarioIncomplete("UNSUPPORTED_ASSERTION:" + str(kind))


def default_send(method: str, origin: str, path: str, body: bytes | None, headers: Mapping[str, str]):
    return evcsp_client.send_json(origin, path, method=method, body=body, headers=headers)


def _is_strong_assertion(assertion: Mapping[str, Any]) -> bool:
    if not isinstance(assertion, Mapping):
        return False
    kind = assertion.get("type")
    if kind in STRONG_ASSERTION_TYPES:
        return True
    # Plain text assertions (e.g. body contains "成功") are never sufficient business proof.
    return False


def _validate_expected_status(step: Mapping[str, Any]) -> Any:
    if "expectedHttpStatus" not in step:
        return None
    raw = step["expectedHttpStatus"]
    values = raw if isinstance(raw, list) else [raw]
    if not values or any(not isinstance(v, int) or isinstance(v, bool) or not (100 <= v <= 599) for v in values):
        raise ScenarioIncomplete("INVALID_EXPECTED_HTTP_STATUS")
    return sorted(set(values))


def _validate_readback_config(readback: Any) -> None:
    if not isinstance(readback, Mapping) or not isinstance(readback.get("query"), str) or not readback.get("query"):
        raise ScenarioIncomplete("INVALID_READBACK")
    identity = readback.get("identity")
    if not isinstance(identity, Mapping):
        raise ScenarioIncomplete("READBACK_IDENTITY_PROOF_MISSING")
    mode = identity.get("mode")
    if mode == "id_set":
        if not isinstance(identity.get("field"), str) or not identity.get("field"):
            raise ScenarioIncomplete("READBACK_IDENTITY_FIELD_MISSING")
        expected = identity.get("expected")
        if not isinstance(expected, list) or not expected:
            raise ScenarioIncomplete("READBACK_IDENTITY_EXPECTED_MISSING")
    elif mode == "query_binding":
        expected = identity.get("expectedParams")
        if not isinstance(expected, list) or not expected:
            raise ScenarioIncomplete("READBACK_IDENTITY_EXPECTED_PARAMS_MISSING")
        if not isinstance(identity.get("description"), str) or not identity.get("description", "").strip():
            raise ScenarioIncomplete("READBACK_IDENTITY_PROOF_MISSING")
    else:
        raise ScenarioIncomplete("READBACK_IDENTITY_MODE_INVALID")
    assertions = readback.get("assert", [])
    if not isinstance(assertions, list):
        raise ScenarioIncomplete("INVALID_READBACK")
    for assertion in assertions:
        validate_assertion_config(assertion)
    by_id = readback.get("byId", [])
    if not isinstance(by_id, list):
        raise ScenarioIncomplete("INVALID_READBACK")
    if by_id and mode != "id_set":
        raise ScenarioIncomplete("BYID_REQUIRES_ID_SET")
    for item in by_id:
        if not isinstance(item, Mapping) or not isinstance(item.get("key"), str) or not item["key"]:
            raise ScenarioIncomplete("INVALID_BYID_ITEM")
        item_assertions = item.get("assert")
        if not isinstance(item_assertions, list) or not item_assertions:
            raise ScenarioIncomplete("INVALID_BYID_ASSERTIONS")
        for assertion in item_assertions:
            validate_assertion_config(assertion)
    if not assertions and not by_id:
        raise ScenarioIncomplete("READBACK_ASSERTIONS_MISSING")


def _readback_assertion_keys(readback: Mapping[str, Any]) -> set[str]:
    keys = {assertion_key(a) for a in readback.get("assert", [])}
    for item in readback.get("byId", []):
        for assertion in item.get("assert", []):
            keys.add(assertion_key(assertion))
    return keys


def check_required_assertions(scenario: Mapping[str, Any],
                              requirements: Mapping[str, Any]) -> list[str]:
    """Independent manifest check: required step/assertion keys must exist in the scenario."""
    missing: list[str] = []
    for step_id, expected in requirements.items():
        steps = [s for s in scenario.get("steps", []) if s.get("id") == step_id]
        if not steps:
            missing.append("MISSING_REQUIRED_STEP:" + step_id)
            continue
        step = steps[0]
        actual = {assertion_key(a) for a in step.get("assert", [])}
        readback = step.get("readback") or {}
        rb_actual = _readback_assertion_keys(readback) if isinstance(readback, Mapping) else set()
        for key in expected.get("assert", []):
            if key not in actual:
                missing.append(f"MISSING_REQUIRED_ASSERTION:{step_id}:{key}")
        for key in expected.get("readbackAssert", []):
            if key not in rb_actual:
                missing.append(f"MISSING_REQUIRED_READBACK_ASSERTION:{step_id}:{key}")
        expected_identity = expected.get("readbackIdentity")
        if expected_identity is not None:
            actual_identity = readback.get("identity", {}).get("mode") if isinstance(readback, Mapping) else None
            if actual_identity != expected_identity:
                missing.append(f"MISSING_REQUIRED_READBACK_IDENTITY:{step_id}:{expected_identity}")
    return missing


class ScenarioRunner:
    def __init__(self, *, send: Callable[..., tuple[int, bytes]] | None = None,
                 readback: Any = None):
        self._send = send or default_send
        self._readback = readback

    def _run_assertions(self, assertions: list[Mapping[str, Any]], status: int, raw: bytes,
                        parsed: Any) -> list[str]:
        failures: list[str] = []
        for assertion in assertions:
            validate_assertion_config(assertion)
            ok, label = check_assertion(assertion, status, raw, parsed)
            if not ok:
                failures.append(label)
        return failures

    def _validate_step(self, step: Mapping[str, Any]) -> tuple[str, list[Mapping[str, Any]], Mapping[str, Any] | None]:
        role = step.get("role", "business")
        if role not in ROLES:
            raise ScenarioIncomplete("INVALID_STEP_ROLE:" + str(role))
        _validate_expected_status(step)
        readback = step.get("readback")
        if readback is not None:
            _validate_readback_config(readback)
        assertions = step.get("assert", [])
        if not isinstance(assertions, list):
            raise ScenarioIncomplete("INVALID_ASSERTION_LIST")
        for assertion in assertions:
            validate_assertion_config(assertion)
        if role == "readback" or step.get("readbackOnly"):
            if readback is None:
                raise ScenarioIncomplete("MISSING_READBACK")
            return role, assertions, readback
        if role in {"business", "verify"}:
            strong = any(_is_strong_assertion(a) for a in assertions)
            if isinstance(readback, Mapping):
                strong = strong or any(_is_strong_assertion(a) for a in readback.get("assert", [])) \
                    or any(_is_strong_assertion(a) for item in readback.get("byId", []) for a in item.get("assert", []))
            if not strong:
                raise ScenarioIncomplete("MISSING_ASSERTION:business/verify step requires structured business assertion:" + str(step.get("id", "step")))
        elif role in {"prepare", "cleanup"}:
            complete = step.get("completeOn")
            if not assertions and complete is None:
                raise ScenarioIncomplete("MISSING_COMPLETION_CONDITION:" + str(step.get("id", "step")))
            if complete is not None:
                validate_assertion_config(complete)
        return role, assertions, readback

    def _execute_readback(self, readback: Mapping[str, Any], ctx: Mapping[str, Any],
                          step_id: str) -> dict[str, Any]:
        rb = render(readback, ctx)
        if self._readback is None:
            raise ScenarioIncomplete("MISSING_READBACK")
        query = rb["query"]
        params = rb.get("params", [])
        if not isinstance(params, list):
            raise ScenarioIncomplete("INVALID_READBACK")
        try:
            rows = self._readback.query(query, params)
        except Exception as exc:
            raise ScenarioIncomplete("READBACK_FAILED:" + type(exc).__name__) from exc
        if not isinstance(rows, list):
            raise ScenarioIncomplete("READBACK_RESULT_INVALID")
        details: dict[str, Any] = {
            "readbackRows": len(rows),
            "readbackSha256": hashlib.sha256(
                json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest(),
            "readbackData": rows[:20],
            "byIdAssertions": 0,
        }
        identity = rb["identity"]
        mode = identity["mode"]
        if mode == "id_set":
            field = identity["field"]
            expected_ids = [str(item) for item in identity["expected"]]
            if len(set(expected_ids)) != len(expected_ids):
                raise ScenarioIncomplete("READBACK_IDENTITY_EXPECTED_DUPLICATE")
            missing_field = [index for index, row in enumerate(rows)
                             if not isinstance(row, Mapping) or field not in row or row[field] is None
                             or str(row[field]) == ""]
            actual_ids = [str(row[field]) for row in rows if isinstance(row, Mapping) and field in row]
            duplicates = sorted({value for value in set(actual_ids) if actual_ids.count(value) > 1})
            actual_set, expected_set = set(actual_ids), set(expected_ids)
            missing = sorted(expected_set - actual_set)
            extra = sorted(actual_set - expected_set)
            identity_ok = (not missing_field and not duplicates and not missing and not extra
                           and len(rows) == len(actual_ids))
            details["readbackIdentity"] = {
                "mode": "id_set", "field": field, "expectedIds": expected_ids,
                "actualIds": actual_ids, "result": "PASS" if identity_ok else "MISMATCH",
                "missing": missing, "extra": extra, "duplicates": duplicates,
                "missingFieldRows": missing_field, "query": query, "params": params,
                "stepId": step_id,
            }
            if missing_field:
                return dict(details, failureStatus="INCOMPLETE", reason="READBACK_IDENTITY_FIELD_MISSING",
                            failed=["READBACK_IDENTITY_FIELD_MISSING:" + field])
            if not identity_ok:
                reason = "READBACK_IDENTITY_DUPLICATE" if duplicates and not (missing or extra) else "READBACK_IDENTITY_MISMATCH"
                return dict(details, failureStatus="BLOCK", reason=reason,
                            failed=["READBACK_IDENTITY:" + reason])
            rows_by_id = {str(row[field]): row for row in rows}
        else:
            expected_params = identity["expectedParams"]
            binding_ok = isinstance(expected_params, list) and bool(expected_params) and _json_equal(params, expected_params)
            details["readbackIdentity"] = {
                "mode": "query_binding", "expectedParams": expected_params, "actualParams": params,
                "description": identity.get("description"), "query": query,
                "result": "PASS" if binding_ok else "MISMATCH", "stepId": step_id,
            }
            if not binding_ok:
                return dict(details, failureStatus="BLOCK", reason="READBACK_IDENTITY_BINDING_MISMATCH",
                            failed=["READBACK_IDENTITY:READBACK_IDENTITY_BINDING_MISMATCH"])
            rows_by_id = None
        failures: list[str] = []
        min_rows = rb.get("minRows")
        if isinstance(min_rows, int) and len(rows) < min_rows:
            failures.append("READBACK_MIN_ROWS")
        row_assertions = rb.get("assert", [])
        details["assertions"] = len(row_assertions)
        details["readbackAssertionIds"] = sorted({
            assertion_key(a) for a in row_assertions
        } | {assertion_key(a) for item in rb.get("byId", []) for a in item.get("assert", [])})
        raw_rows = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        failures.extend(self._run_assertions(row_assertions, 200, raw_rows, rows))
        by_id_results = []
        for item in rb.get("byId", []):
            key = str(item["key"])
            row = rows_by_id.get(key) if rows_by_id is not None else None
            if row is None:
                failures.append("READBACK_BYID_MISSING:" + key)
                by_id_results.append({"key": key, "status": "BLOCK", "failed": ["READBACK_BYID_MISSING"]})
                continue
            raw_row = json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            failures_row = [key + ":" + label for label in
                            self._run_assertions(item.get("assert", []), 200, raw_row, row)]
            if failures_row:
                failures.extend(failures_row)
                by_id_results.append({"key": key, "status": "BLOCK", "failed": failures_row})
            else:
                by_id_results.append({"key": key, "status": "PASS"})
            details["byIdAssertions"] += len(item.get("assert", []))
        if by_id_results:
            details["byIdResults"] = by_id_results
        if failures:
            return dict(details, failureStatus="BLOCK", reason="READBACK_ASSERTION_FAILED", failed=failures)
        return dict(details, failureStatus=None, reason=None, failed=[])

    def _apply_readback(self, step_id: str, readback: Mapping[str, Any], ctx: Mapping[str, Any],
                        record: dict[str, Any], evidence: dict[str, Any], captured: dict[str, Any]) -> dict[str, Any] | None:
        result = self._execute_readback(readback, ctx, step_id)
        record.update({k: v for k, v in result.items() if k in {
            "readbackRows", "readbackSha256", "readbackData", "readbackIdentity", "assertions",
            "byIdAssertions", "byIdResults", "readbackAssertionIds"}})
        if result.get("failureStatus"):
            record.update(status=result["failureStatus"], failed=result.get("failed", []),
                          reason=result["reason"])
            evidence["steps"].append(record)
            evidence["status"] = result["failureStatus"]
            evidence["reason"] = result["reason"]
            evidence["gaps"].append(result["reason"])
            evidence["context"] = dict(captured)
            return evidence
        return None

    def run(self, scenario: Mapping[str, Any], origin: str, context: Mapping[str, Any] | None = None,
            requirements: Mapping[str, Any] | None = None) -> dict[str, Any]:
        ctx = dict(context or {})
        captured: dict[str, Any] = {}
        evidence: dict[str, Any] = {"scenarioId": scenario.get("id"), "steps": [], "status": "INCOMPLETE",
                                    "gaps": []}
        steps = scenario.get("steps", [])
        if not isinstance(steps, list) or not steps:
            evidence["reason"] = "EMPTY_SCENARIO"
            evidence["gaps"].append("EMPTY_SCENARIO")
            evidence["context"] = {}
            return evidence
        if requirements is not None:
            missing_required = check_required_assertions(scenario, requirements)
            if missing_required:
                evidence["reason"] = "REQUIRED_ASSERTION_MISSING"
                evidence["gaps"].extend(missing_required)
                evidence["context"] = {}
                return evidence
        required_steps = scenario.get("requiredSteps")
        if isinstance(required_steps, list):
            present = {s.get("id") for s in steps if isinstance(s, Mapping)}
            missing_steps = [sid for sid in required_steps if sid not in present]
            if missing_steps:
                evidence["reason"] = "MISSING_REQUIRED_STEP"
                evidence["gaps"].extend("MISSING_REQUIRED_STEP:" + str(sid) for sid in missing_steps)
                evidence["context"] = {}
                return evidence

        for index, step in enumerate(steps):
            if not isinstance(step, Mapping):
                evidence["reason"] = "INVALID_STEP"
                evidence["gaps"].append(f"INVALID_STEP:{index}")
                evidence["context"] = dict(captured)
                return evidence
            step_id = str(step.get("id", f"step-{index + 1}"))
            record: dict[str, Any] = {"id": step_id}
            try:
                role, assertions, readback = self._validate_step(step)
                record["role"] = role
                if role == "readback" or step.get("readbackOnly"):
                    stopped = self._apply_readback(step_id, readback, ctx, record, evidence, captured)
                    if stopped:
                        return stopped
                    record["status"] = "PASS"
                    evidence["steps"].append(record)
                    continue

                method = str(step.get("method", "POST")).upper()
                path = render(step["path"], ctx)
                body_obj = render(step.get("body"), ctx) if "body" in step else None
                headers = render(step.get("headers", {}), ctx)
                rendered_assertions = [render(a, ctx) for a in assertions]
                rendered_readback = render(readback, ctx) if readback is not None else None
                complete_on = render(step.get("completeOn"), ctx) if step.get("completeOn") is not None else None
                explicit_status = render(step.get("expectedHttpStatus"), ctx) if "expectedHttpStatus" in step else None
                if explicit_status is not None:
                    values = explicit_status if isinstance(explicit_status, list) else [explicit_status]
                    if not values or any(not isinstance(v, int) or isinstance(v, bool) or not (100 <= v <= 599) for v in values):
                        raise ScenarioIncomplete("INVALID_EXPECTED_HTTP_STATUS")
                payload = None
                if body_obj is not None:
                    payload = json.dumps(body_obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
                    headers.setdefault("Content-Type", "application/json; charset=UTF-8")
                    record["requestSha256"] = hashlib.sha256(payload).hexdigest()
                try:
                    status, raw = self._send(method, origin, path, payload, headers)
                except Exception as exc:
                    raise ScenarioIncomplete("HTTP_EXCEPTION:" + type(exc).__name__) from exc
                parsed = None
                try:
                    parsed = json.loads(raw)
                except (ValueError, UnicodeError):
                    parsed = None
                explicit_http_assertions = [a for a in rendered_assertions if a.get("type") == "httpStatus"]
                if explicit_status is not None:
                    allowed = set(explicit_status if isinstance(explicit_status, list) else [explicit_status])
                    expected_desc = sorted(allowed)
                elif explicit_http_assertions:
                    allowed = {a["equals"] for a in explicit_http_assertions}
                    expected_desc = sorted(allowed)
                else:
                    allowed = None
                    expected_desc = "2xx"
                status_ok = (200 <= status < 300) if allowed is None else (status in allowed)
                record.update(method=method, path=path, httpStatus=status,
                              expectedHttpStatus=expected_desc, httpStatusOk=status_ok,
                              responseSha256=hashlib.sha256(raw).hexdigest())
                all_assertions = list(rendered_assertions)
                if complete_on is not None:
                    all_assertions.append(complete_on)
                record["assertions"] = len(all_assertions)
                record["assertionIds"] = sorted({assertion_key(a) for a in all_assertions})
                failures = self._run_assertions(all_assertions, status, raw, parsed)
                if not status_ok:
                    failures.insert(0, f"HTTP_STATUS_MISMATCH:actual={status}:expected={expected_desc}")
                if failures:
                    reason = "ASSERTION_FAILED" if status_ok else "HTTP_STATUS_MISMATCH"
                    record.update(status="BLOCK", failed=failures, reason=reason)
                    evidence["steps"].append(record)
                    evidence["status"] = "BLOCK"
                    evidence["reason"] = reason
                    evidence["context"] = dict(captured)
                    return evidence
                for name, pointer in (step.get("capture") or {}).items():
                    try:
                        ctx[name] = json_path(parsed, pointer)
                        captured[name] = ctx[name]
                    except (ScenarioError, TypeError):
                        raise ScenarioIncomplete("CAPTURE_MISSING:" + name)
                if rendered_readback is not None:
                    stopped = self._apply_readback(step_id, rendered_readback, ctx, record, evidence, captured)
                    if stopped:
                        return stopped
                record["status"] = "PASS"
                evidence["steps"].append(record)
            except ScenarioIncomplete as exc:
                record.update(status="INCOMPLETE", reason=str(exc))
                evidence["steps"].append(record)
                evidence["status"] = "INCOMPLETE"
                evidence["reason"] = str(exc)
                evidence["gaps"].append(str(exc))
                evidence["context"] = dict(captured)
                return evidence
            except (KeyError, ScenarioError, OSError, ValueError, json.JSONDecodeError) as exc:
                reason = str(exc) if isinstance(exc, ScenarioError) else type(exc).__name__
                record.update(status="INCOMPLETE", reason=reason)
                evidence["steps"].append(record)
                evidence["status"] = "INCOMPLETE"
                evidence["reason"] = reason
                evidence["gaps"].append(reason)
                evidence["context"] = dict(captured)
                return evidence

        evidence["status"] = "PASS"
        evidence["reason"] = "ALL_REQUIRED_ASSERTIONS_PASSED"
        evidence["context"] = dict(captured)
        return evidence


def run_suite(scenarios: list[Mapping[str, Any]], scenario_requirements: Mapping[str, Mapping[str, Any]],
              origin: str, *, send=None, readback=None, contexts: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """Run a set of scenarios and require every manifest scenario to be present and PASS."""
    by_id = {s.get("id"): s for s in scenarios}
    runner = ScenarioRunner(send=send, readback=readback)
    results = []
    overall = "PASS"
    gaps = []
    for scenario_id, requirements in scenario_requirements.items():
        if scenario_id not in by_id:
            gaps.append("MISSING_REQUIRED_SCENARIO:" + scenario_id)
            results.append({"scenarioId": scenario_id, "status": "INCOMPLETE", "reason": "MISSING_REQUIRED_SCENARIO"})
            overall = "INCOMPLETE"
            continue
        context = (contexts or {}).get(scenario_id, {})
        result = runner.run(by_id[scenario_id], origin, context, requirements=requirements)
        results.append(result)
        if result["status"] == "BLOCK":
            overall = "BLOCK"
        elif result["status"] != "PASS" and overall == "PASS":
            overall = "INCOMPLETE"
    if overall == "PASS" and not results:
        overall = "INCOMPLETE"
        gaps.append("EMPTY_SUITE")
    return {"status": overall, "gaps": gaps, "results": results}
