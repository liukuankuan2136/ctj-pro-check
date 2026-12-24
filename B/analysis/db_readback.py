"""Read-only DB snapshot/readback helper for state and side-effect assertions.

Connections and credentials are injected by the caller (test environment only).
Only explicitly registered SELECT queries are allowed; writes are rejected.
"""
from __future__ import annotations

import datetime as _dt
import decimal
import hashlib
import json
from typing import Any, Mapping, Sequence


class ReadbackError(ValueError):
    pass


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    return str(value)


class ReadOnlyDatabase:
    def __init__(self, connection: Any, queries: Mapping[str, str]):
        self._connection = connection
        self._queries: dict[str, str] = {}
        for name, sql in queries.items():
            normalized = " ".join(sql.strip().split())
            if not normalized.upper().startswith("SELECT "):
                raise ReadbackError("ONLY_SELECT_ALLOWED:" + name)
            if ";" in normalized.rstrip(";"):
                raise ReadbackError("MULTI_STATEMENT_NOT_ALLOWED:" + name)
            self._queries[name] = sql

    def query_names(self) -> tuple[str, ...]:
        return tuple(sorted(self._queries))

    def query(self, name: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        if name not in self._queries:
            raise ReadbackError("UNKNOWN_QUERY:" + str(name))
        cursor = self._connection.cursor()
        try:
            cursor.execute(self._queries[name], tuple(params))
            columns = [column[0] for column in (cursor.description or [])]
            rows = cursor.fetchall()
        finally:
            cursor.close()
        result = []
        for row in rows:
            if isinstance(row, Mapping):
                result.append({key: _jsonable(row[key]) for key in row})
            else:
                result.append({columns[i]: _jsonable(row[i]) for i in range(len(columns))})
        result.sort(key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True))
        return result

    def snapshot(self, requests: Sequence[tuple[str, Sequence[Any]]]) -> dict[str, Any]:
        """requests: [(query_name, params), ...]; names with same query+params aggregate."""
        result = {}
        for query_name, params in requests:
            key = query_name + "(" + ",".join(str(p) for p in params) + ")"
            result[key] = self.query(query_name, params)
        payload = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return {"data": result, "sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest()}


def diff_snapshots(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return per-query changes between two snapshot() results."""
    b = before.get("data", before)
    a = after.get("data", after)
    diffs = []
    for key in sorted(set(b) | set(a)):
        if b.get(key) != a.get(key):
            diffs.append({"query": key, "before": b.get(key), "after": a.get(key)})
    return diffs


def assert_unchanged(before: Mapping[str, Any], after: Mapping[str, Any]) -> bool:
    return before.get("sha256") == after.get("sha256") and not diff_snapshots(before, after)
