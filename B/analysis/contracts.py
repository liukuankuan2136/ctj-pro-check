"""Run reviewed JSON cases. No scripts, URLs or executable expressions from the product."""
import hashlib
import http.client
import json
import ssl
from urllib.parse import urlsplit

import yaml


def load(data):
    contracts = {}
    doc = yaml.safe_load(data)
    if doc.get("formatVersion", 1) not in (1, 2):
        raise ValueError("UNKNOWN_FORMAT")
    for item in doc["interfaces"]:
        if (doc.get("formatVersion") == 2) != ("runtime" in item):
            raise ValueError("INVALID_RUNTIME")
        key = item["id"]
        if not key or key in contracts or not item["assertions"]:
            raise ValueError("missing or duplicated contract")
        contracts[key] = item
    if not contracts:
        raise ValueError("empty contract set")
    return contracts


def send(origin, endpoint, body):
    url = urlsplit(origin)
    path = endpoint["path"]
    if (not url.hostname or url.username or url.path not in ("", "/") or url.query or url.fragment
            or endpoint["method"] not in {"GET", "POST", "PUT", "PATCH", "DELETE"}
            or not path.startswith("/") or path.startswith("//")):
        raise ValueError("invalid controlled test target")
    if url.scheme == "https":
        client = http.client.HTTPSConnection(url.hostname, url.port, timeout=10, context=ssl.create_default_context())
    elif url.scheme == "http" and url.hostname in {"127.0.0.1", "::1"}:
        client = http.client.HTTPConnection(url.hostname, url.port, timeout=10)
    else:
        raise ValueError("HTTPS required outside loopback")
    try:
        client.request(endpoint["method"], path, None if body is None else json.dumps(body).encode(),
                       {"Content-Type": "application/json"})
        response = client.getresponse()
        raw = response.read(8_388_609)
        if len(raw) > 8_388_608:
            raise ValueError("unexpected HTTP status or response size")
        return response.status, raw
    finally:
        client.close()


def request(origin, endpoint, body):
    if endpoint["method"] != "POST":
        raise ValueError("legacy endpoint must use POST")
    status, raw = send(origin, endpoint, body)
    if status != 200:
        raise ValueError("unexpected HTTP status")
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def field(obj, path):
    for key in path.split("."):
        if not isinstance(obj, dict):
            raise ValueError("unexpected response structure")
        obj = obj.get(key)
    return obj


def check_modes(item, assertion, fixture, origin):
    selector = assertion["selectionField"]
    expected = assertion["expectation"]
    values = item["shape"]["request"][selector]["documentedValues"]
    if not values or [e["value"] for e in expected] != values or len(set(values)) != len(values):
        raise ValueError("missing or duplicated selection case")
    types = {"string": str, "object": dict, "array": list, "integer": int}
    fields = item["shape"]["response"]["trackedFields"]
    # Validate the test fixture before the first request, never use a missing success field as proof.
    success = fixture["success"]
    if not success or any(v is None for v in success.values()):
        raise ValueError("missing business success expectation")
    for key, spec in item["shape"]["request"].items():
        if key == selector or not spec.get("required"):
            continue
        value = fixture["body"][key]
        if type(value) is not types[spec["type"]] or (spec.get("nonBlank") and not value.strip()):
            raise ValueError("invalid request fixture")
    for case in expected:
        if not case["includes"]:
            raise ValueError("empty expectation")
        body = {**fixture["body"], selector: case["value"]}
        response, sha = request(origin, item["endpoint"], body)
        if any(field(response, k) != v or type(field(response, k)) is not type(v)
                              for k, v in success.items()):
            raise ValueError("business success not established")
        failed = []
        for key, source in assertion.get("requestEcho", {}).items():
            actual = field(response, key)
            if type(actual) is not types[fields[key]] or actual != body[source]:
                failed.append(key)
        for key in case["includes"]:
            value = field(response, key)
            if type(value) is not types[fields[key]] or not value:
                failed.append(key)
                continue
            children = assertion.get("requiredChildren", {}).get(key, [])
            if not children:
                continue
            array = isinstance(value, list)
            for index, obj in enumerate(value if array else [value]):
                prefix = f"{key}[{index}]" if array else key
                if not isinstance(obj, dict):
                    failed.append(prefix)
                    continue
                for child in children:
                    path = (key + "[]" if array else key) + "." + child
                    actual = obj.get(child)
                    if type(actual) is not types[fields[path]] or (isinstance(actual, str) and not actual.strip()):
                        failed.append(prefix + "." + child)
        for key in case.get("omitsContent", []):
            if field(response, key) is not None:
                failed.append(key)
        yield {"value": case["value"], "responseSha256": sha, "failed": failed}


def execute(item, fixture, origin):
    if "runtime" in item:
        from . import v5
        return v5.execute(item, fixture, origin, send)
    results = []
    for assertion in item["assertions"]:
        check = assertion["verification"]
        row = {"interfaceId": item["id"], "version": item["version"], "assertion": assertion["id"],
               "caseId": check["caseId"], "status": "INCOMPLETE"}
        results.append(row)
        if check["type"] != "contract-test" or check["caseId"] != "voucher-download-modes":
            row["reason"] = "NO_EXECUTOR"
            continue
        try:
            # Record each observed failure even if a subsequent request cannot complete.
            rows = row["observations"] = []
            for observed in check_modes(item, assertion, fixture, origin):
                rows.append(observed)
            row["status"] = "BLOCK" if any(r["failed"] for r in rows) else "PASS"
        except (KeyError, TypeError, ValueError, OSError, http.client.HTTPException) as exc:
            row["reason"] = type(exc).__name__
            if any(r["failed"] for r in rows):
                row["status"] = "BLOCK"
    return results
