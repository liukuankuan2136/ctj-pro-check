"""Minimal deterministic multi-step scenario runner (G03/G04 prototype).

Scenarios are data-only JSON: HTTP steps, variable captures from JSON responses,
assertions, optional read-only DB readback. No product classes are loaded and no
expression language is evaluated.

State semantics:
- PASS: every required step/assertion completed with evidence and satisfied.
- BLOCK: an explicit assertion or readback expectation was violated.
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
        rb_actual = {assertion_key(a) for a in (step.get("readback") or {}).get("assert", [])}
        for key in expected.get("assert", []):
            if key not in actual:
                missing.append(f"MISSING_REQUIRED_ASSERTION:{step_id}:{key}")
        for key in expected.get("readbackAssert", []):
            if key not in rb_actual:
                missing.append(f"MISSING_REQUIRED_READBACK_ASSERTION:{step_id}:{key}")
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
        readback = step.get("readback")
        if readback is not None:
            if not isinstance(readback, Mapping) or not readback.get("query"):
                raise ScenarioIncomplete("INVALID_READBACK")
            rb_assertions = readback.get("assert", [])
            if not isinstance(rb_assertions, list):
                raise ScenarioIncomplete("INVALID_READBACK")
            for assertion in rb_assertions:
                validate_assertion_config(assertion)
        else:
            rb_assertions = []
        assertions = step.get("assert", [])
        if not isinstance(assertions, list):
            raise ScenarioIncomplete("INVALID_ASSERTION_LIST")
        for assertion in assertions:
            validate_assertion_config(assertion)
        if role == "readback" or step.get("readbackOnly"):
            if readback is None:
                raise ScenarioIncomplete("MISSING_READBACK")
            if not rb_assertions:
                raise ScenarioIncomplete("MISSING_ASSERTION:readback")
            return role, assertions, readback
        if role in {"business", "verify"}:
            if not assertions and not rb_assertions:
                raise ScenarioIncomplete("MISSING_ASSERTION:" + str(step.get("id", "step")))
        elif role in {"prepare", "cleanup"}:
            complete = step.get("completeOn")
            if not assertions and complete is None:
                raise ScenarioIncomplete("MISSING_COMPLETION_CONDITION:" + str(step.get("id", "step")))
            if complete is not None:
                validate_assertion_config(complete)
        return role, assertions, readback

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
                    if self._readback is None:
                        raise ScenarioIncomplete("MISSING_READBACK")
                    rb_rendered = render(readback, ctx)
                    params = rb_rendered.get("params", [])
                    try:
                        rows = self._readback.query(rb_rendered["query"], params)
                    except Exception as exc:
                        raise ScenarioIncomplete("READBACK_FAILED:" + type(exc).__name__) from exc
                    record["readbackSha256"] = hashlib.sha256(
                        json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                    ).hexdigest()
                    record["readbackRows"] = len(rows)
                    record["readbackData"] = rows[:20]
                    min_rows = rb_rendered.get("minRows")
                    rb_failures = self._run_assertions(rb_rendered.get("assert", []), 200, b"", rows)
                    if isinstance(min_rows, int) and len(rows) < min_rows:
                        rb_failures.append("READBACK_MIN_ROWS")
                    record["assertions"] = len(rb_rendered.get("assert", []))
                    if rb_failures:
                        record.update(status="BLOCK", failed=rb_failures)
                        evidence["steps"].append(record)
                        evidence["status"] = "BLOCK"
                        evidence["reason"] = "READBACK_ASSERTION_FAILED"
                        evidence["context"] = dict(captured)
                        return evidence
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
                record.update(method=method, path=path, httpStatus=status,
                              responseSha256=hashlib.sha256(raw).hexdigest())
                all_assertions = list(rendered_assertions)
                if complete_on is not None:
                    all_assertions.append(complete_on)
                record["assertions"] = len(all_assertions)
                failures = self._run_assertions(all_assertions, status, raw, parsed)
                if failures:
                    record.update(status="BLOCK", failed=failures)
                    evidence["steps"].append(record)
                    evidence["status"] = "BLOCK"
                    evidence["reason"] = "ASSERTION_FAILED"
                    evidence["context"] = dict(captured)
                    return evidence
                for name, pointer in (step.get("capture") or {}).items():
                    try:
                        ctx[name] = json_path(parsed, pointer)
                        captured[name] = ctx[name]
                    except (ScenarioError, TypeError):
                        raise ScenarioIncomplete("CAPTURE_MISSING:" + name)
                if rendered_readback is not None:
                    if self._readback is None:
                        raise ScenarioIncomplete("MISSING_READBACK")
                    try:
                        rows = self._readback.query(rendered_readback["query"], rendered_readback.get("params", []))
                    except Exception as exc:
                        raise ScenarioIncomplete("READBACK_FAILED:" + type(exc).__name__) from exc
                    record["readbackSha256"] = hashlib.sha256(
                        json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                    ).hexdigest()
                    record["readbackRows"] = len(rows)
                    record["readbackData"] = rows[:20]
                    min_rows = rendered_readback.get("minRows")
                    rb_failures = self._run_assertions(rendered_readback.get("assert", []), 200, b"", rows)
                    if isinstance(min_rows, int) and len(rows) < min_rows:
                        rb_failures.append("READBACK_MIN_ROWS")
                    if rb_failures:
                        record.update(status="BLOCK", failed=rb_failures)
                        evidence["steps"].append(record)
                        evidence["status"] = "BLOCK"
                        evidence["reason"] = "READBACK_ASSERTION_FAILED"
                        evidence["context"] = dict(captured)
                        return evidence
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
