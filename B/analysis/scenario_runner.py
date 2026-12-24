"""Minimal deterministic multi-step scenario runner (G03/G04 prototype).

Scenarios are data-only JSON: HTTP steps, variable captures from JSON responses,
assertions, optional read-only DB readback. No product classes are loaded and no
expression language is evaluated. Missing callbacks/variables become INCOMPLETE,
failed assertions become BLOCK, and a fully satisfied scenario becomes PASS.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable, Mapping

from . import evcsp_client

VAR_RE = re.compile(r"\$\{([A-Za-z0-9_.-]+)\}")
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
    if path == "$":
        return data
    return current[0] if len(current) == 1 else current


def render(value: Any, context: Mapping[str, Any]) -> Any:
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


def check_assertion(assertion: Mapping[str, Any], status: int, raw: bytes, parsed: Any) -> tuple[bool, str]:
    kind = assertion.get("type")
    if kind == "httpStatus":
        return status == assertion.get("equals"), "HTTP_STATUS"
    if kind == "bodyContains":
        expected = str(assertion.get("value", ""))
        return expected in raw.decode("utf-8", errors="replace"), "BODY_CONTAINS"
    if kind == "jsonEquals":
        try:
            value = json_path(parsed, assertion["path"])
        except (ScenarioError, TypeError):
            return False, "JSON_EQUALS"
        return _json_equal(value, assertion.get("equals")), "JSON_EQUALS:" + str(assertion.get("path"))
    if kind == "jsonExists":
        try:
            json_path(parsed, assertion["path"])
            return True, "JSON_EXISTS"
        except (ScenarioError, TypeError):
            return False, "JSON_EXISTS:" + str(assertion.get("path"))
    if kind == "jsonNotExists":
        try:
            json_path(parsed, assertion["path"])
        except (ScenarioError, TypeError):
            return True, "JSON_NOT_EXISTS"
        return assertion.get("equalsNull", False) and json_path(parsed, assertion["path"]) is None, "JSON_NOT_EXISTS:" + str(assertion.get("path"))
    if kind == "jsonContains":
        try:
            value = json_path(parsed, assertion["path"])
        except (ScenarioError, TypeError):
            return False, "JSON_CONTAINS:" + str(assertion.get("path"))
        expected = assertion.get("value")
        if isinstance(value, str) and isinstance(expected, str):
            return expected in value, "JSON_CONTAINS"
        if isinstance(value, list):
            return any(_json_equal(item, expected) for item in value), "JSON_CONTAINS"
        return False, "JSON_CONTAINS"
    raise ScenarioError("UNSUPPORTED_ASSERTION:" + str(kind))


def default_send(method: str, origin: str, path: str, body: bytes | None, headers: Mapping[str, str]):
    return evcsp_client.send_json(origin, path, method=method, body=body, headers=headers)


class ScenarioRunner:
    def __init__(self, *, send: Callable[..., tuple[int, bytes]] | None = None,
                 readback: Any = None):
        self._send = send or default_send
        self._readback = readback

    def _step_assertions(self, assertions: list[Mapping[str, Any]], status: int, raw: bytes,
                         parsed: Any) -> list[str]:
        failures: list[str] = []
        for assertion in assertions:
            ok, label = check_assertion(assertion, status, raw, parsed)
            if not ok:
                failures.append(label)
        return failures

    def run(self, scenario: Mapping[str, Any], origin: str, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        ctx = dict(context or {})
        captured = {}
        evidence: dict[str, Any] = {"scenarioId": scenario.get("id"), "steps": [], "status": "PASS"}
        for index, step in enumerate(scenario.get("steps", [])):
            step_id = step.get("id", f"step-{index + 1}")
            record: dict[str, Any] = {"id": step_id}
            try:
                method = str(step.get("method", "POST")).upper()
                path = render(step["path"], ctx)
                body_obj = render(step.get("body"), ctx) if "body" in step else None
                headers = render(step.get("headers", {}), ctx)
                payload = None
                if body_obj is not None:
                    payload = json.dumps(body_obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
                    headers.setdefault("Content-Type", "application/json; charset=UTF-8")
                    record["requestSha256"] = hashlib.sha256(payload).hexdigest()
                status, raw = self._send(method, origin, path, payload, headers)
                parsed = None
                try:
                    parsed = json.loads(raw)
                except (ValueError, UnicodeError):
                    parsed = None
                record.update(method=method, path=path, httpStatus=status,
                              responseSha256=hashlib.sha256(raw).hexdigest())
                failures = self._step_assertions(step.get("assert", []), status, raw, parsed)
                record["assertions"] = len(step.get("assert", []))
                if failures:
                    record["status"] = "BLOCK"
                    record["failed"] = failures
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
                        record["status"] = "INCOMPLETE"
                        record["reason"] = "CAPTURE_MISSING:" + name
                        evidence["steps"].append(record)
                        evidence["status"] = "INCOMPLETE"
                        evidence["reason"] = record["reason"]
                        evidence["context"] = dict(captured)
                        return evidence
                if "readback" in step:
                    readback = step["readback"]
                    if self._readback is None:
                        raise ScenarioIncomplete("MISSING_READBACK")
                    query = readback["query"]
                    params = render(readback.get("params", []), ctx)
                    rows = self._readback.query(query, params)
                    record["readbackSha256"] = hashlib.sha256(
                        json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                    ).hexdigest()
                    rb_failures = self._step_assertions(readback.get("assert", []), 200, b"", rows)
                    record["readbackRows"] = len(rows)
                    if rb_failures:
                        record["status"] = "BLOCK"
                        record["failed"] = rb_failures
                        evidence["steps"].append(record)
                        evidence["status"] = "BLOCK"
                        evidence["reason"] = "READBACK_ASSERTION_FAILED"
                        evidence["context"] = dict(captured)
                        return evidence
                record["status"] = "PASS"
                evidence["steps"].append(record)
            except ScenarioIncomplete as exc:
                record["status"] = "INCOMPLETE"
                record["reason"] = str(exc)
                evidence["steps"].append(record)
                evidence["status"] = "INCOMPLETE"
                evidence["reason"] = str(exc)
                evidence["context"] = dict(captured)
                return evidence
            except (KeyError, ScenarioError, OSError, ValueError) as exc:
                reason = str(exc) if isinstance(exc, ScenarioError) else type(exc).__name__
                record["status"] = "INCOMPLETE"
                record["reason"] = reason
                evidence["steps"].append(record)
                evidence["status"] = "INCOMPLETE"
                evidence["reason"] = reason
                evidence["context"] = dict(captured)
                return evidence
        evidence["context"] = dict(captured)
        return evidence
