"""Deterministic format-2 assertions. Data only, no expression evaluator or dynamic imports."""
import hashlib
import http.client
import itertools
import json
import math
import re
from urllib.parse import quote, urlencode

from jsonschema import Draft202012Validator

MISSING = object()


def parts(path):
    return [p.replace("~1", "/").replace("~0", "~") for p in path[1:].split("/")]


def lookup(obj, path):
    for key in parts(path):
        if isinstance(obj, dict):
            obj = obj.get(key, MISSING)
        elif isinstance(obj, list) and re.fullmatch("0|[1-9][0-9]*", key) and int(key) < len(obj):
            obj = obj[int(key)]
        else:
            return MISSING
    return obj


def same(a, b):
    if a is MISSING or b is MISSING:
        return False
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(b, sort_keys=True, allow_nan=False)


def check(test, req, response):
    value = lookup(response, test["path"])
    match test["op"]:
        case "exists":
            return value is not MISSING
        case "absentOrNull":
            return value is MISSING or value is None
        case "notEmpty":
            return bool(value.strip()) if isinstance(value, str) else isinstance(value, (list, dict)) and bool(value)
        case "equalsRequest":
            return same(value, lookup(req, test["from"]))
        case "equals":
            return same(value, test["value"])
        case _:
            raise ValueError("UNKNOWN_OPERATOR")


def validate_schema(node):
    if isinstance(node, list):
        for child in node:
            validate_schema(child)
    elif isinstance(node, dict):
        if any(k in node for k in ("$ref", "$dynamicRef", "$recursiveRef", "$schema")):
            raise ValueError("USE_INLINE_SCHEMA")
        for child in node.values():
            validate_schema(child)


def validate(runtime):
    item = runtime["contract"]
    schema = runtime["schema"]
    validate_schema(schema)
    Draft202012Validator.check_schema(schema)
    if not isinstance(schema, dict) or not schema or not runtime["fixtures"]:
        raise ValueError("EMPTY_SCHEMA_OR_FIXTURES")
    endpoint = item["endpoint"]
    slots = set(re.findall(r"\{([^{}]+)\}", endpoint["path"]))
    fields = item.get("request", {})
    if any(s["type"] in {"object", "array"} for s in fields.get("path", {}).values()):
        raise ValueError("INVALID_PATH_PARAMETER")
    if slots != set(fields.get("path", {})) or endpoint["method"] == "GET" and "body" in fields:
        raise ValueError("ENDPOINT_PARAMETERS")
    ids = set()
    for group in item["assertions"]:
        if group["id"] in ids:
            raise ValueError("DUPLICATE_ASSERTION")
        ids.add(group["id"])
        pointers = [c["from"] for c in group["checks"] if "from" in c]
        if "when" in group:
            pointers.append(group["when"]["path"])
        for pointer in pointers:
            area, name, *_ = parts(pointer)
            if name not in fields.get(area, {}):
                raise ValueError("UNKNOWN_REQUEST_FIELD")
    for fixture in runtime["fixtures"].values():
        if set(fixture) - {"path", "query", "body", "matrix"}:
            raise ValueError("UNKNOWN_FIXTURE_FIELD")
        list(expand(fields, fixture, {}))


def expand(fields, fixture, override):
    if set(override) - fields.keys() or set(fixture) - fields.keys() - {"matrix"}:
        raise ValueError("UNKNOWN_PARAMETER_GROUP")
    matrix = fixture.get("matrix", {})
    if any(not isinstance(v, list) or not v for v in matrix.values()) or math.prod(map(len, matrix.values())) > 100:
        raise ValueError("INVALID_MATRIX")
    for combination in itertools.product(*matrix.values()):
        req = {k: {**fixture.get(k, {}), **override.get(k, {})} for k in fields}
        for pointer, value in zip(matrix, combination):
            area, name = parts(pointer)
            if not pointer.startswith("/") or name not in fields.get(area, {}):
                raise ValueError("INVALID_MATRIX_PATH")
            req[area][name] = value
        for area, specs in fields.items():
            if req[area].keys() - specs.keys():
                raise ValueError("UNKNOWN_PARAMETER")
            for name, spec in specs.items():
                value = req[area].get(name, MISSING)
                if value is MISSING and not spec["required"] and area != "path":
                    continue
                if (not Draft202012Validator.TYPE_CHECKER.is_type(value, spec["type"])
                        or spec.get("nonBlank") and not value.strip()):
                    raise ValueError("INVALID_PARAMETER")
        yield req


def target(endpoint, req):
    path = endpoint["path"]
    for key, value in req.get("path", {}).items():
        if str(value) in ("", ".", ".."):
            raise ValueError("INVALID_PATH")
        path = path.replace("{" + key + "}", quote(str(value), safe=""))
    if req.get("query"):
        path += "?" + urlencode(req["query"], doseq=True)
    return dict(endpoint, path=path)


def execute(item, fixture, origin, send):
    runtime = item["runtime"]
    version = item["version"]
    identity = {"interfaceId": item["id"], "version": version}
    result = []
    for ref in item.get("businessRules", []):
        result.append(dict(identity, assertion=ref, status="INCOMPLETE", reason="NO_EXECUTOR"))
    if "payload" in item:
        result.append(dict(identity, assertion="payload", status="INCOMPLETE", reason="NO_PAYLOAD_EXECUTOR"))
    fields = item.get("request", {})
    seen = set()
    covered = {a["id"]: False for a in item["assertions"]}
    try:
        if fixture.get("approved") is not True or not same(fixture.get("version"), version):
            raise ValueError("UNAPPROVED_FIXTURE")
        if set(fixture.get("overrides", {})) - runtime["fixtures"].keys():
            raise ValueError("UNKNOWN_FIXTURE")
        success = fixture.get("success", {})
        if not success and fixture.get("schemaOnly") is not True:
            raise ValueError("MISSING_SUCCESS_CRITERIA")
        if any(not k.startswith("/") or v is None for k, v in success.items()):
            raise ValueError("INVALID_SUCCESS_CRITERIA")
        validator = Draft202012Validator(runtime["schema"])
        for ref, sample in runtime["fixtures"].items():
            overrides = fixture.get("overrides", {}).get(ref, {})
            for index, req in enumerate(expand(fields, sample, overrides)):
                row = dict(identity, caseId=ref, index=index, status="INCOMPLETE", failed=[], assertions=[])
                result.append(row)
                for area, specs in fields.items():
                    for name in specs:
                        if name in req[area]:
                            seen.add((area, name, json.dumps(req[area][name], sort_keys=True)))
                active = []
                for group in item["assertions"]:
                    cond = group.get("when")
                    if cond:
                        value = lookup(req, cond["path"])
                        if value is MISSING:
                            raise ValueError("MISSING_CONDITION_INPUT")
                        if not same(value, cond["equals"]):
                            continue
                    active.append(group)
                    covered[group["id"]] = True
                    row["assertions"].append(group["id"])
                status, raw = send(origin, target(item["endpoint"], req), req.get("body"))
                row.update(httpStatus=status, responseSha256=hashlib.sha256(raw).hexdigest())
                if status != item["response"]["status"]:
                    row.update(status="BLOCK", failed=["HTTP_STATUS"])
                    continue
                try:
                    response = json.loads(raw)
                except (ValueError, UnicodeError):
                    row.update(status="BLOCK", failed=["INVALID_JSON"])
                    continue
                if any(not same(lookup(response, k), v) for k, v in success.items()):
                    row["failed"].append("BUSINESS_STATUS")
                for error in itertools.islice(validator.iter_errors(response), 20):
                    row["failed"].append("schema:" + error.json_path + ":" + str(error.validator))
                for group in active:
                    for test in group["checks"]:
                        if not check(test, req, response):
                            row["failed"].append(group["id"] + ":" + test["path"])
                row["status"] = "BLOCK" if row["failed"] else "PASS"
        missing = [key for key, ok in covered.items() if not ok]
        for area, specs in fields.items():
            for name, spec in specs.items():
                if any((area, name, json.dumps(v, sort_keys=True)) not in seen for v in spec.get("documentedValues", [])):
                    missing.append(area + "/" + name)
        if missing:
            result.append(dict(identity, status="INCOMPLETE", reason="MISSING_COVERAGE", missing=missing))
    except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException) as error:
        reason = str(error) if re.fullmatch("[A-Z_]+", str(error)) else type(error).__name__
        result.append(dict(identity, status="INCOMPLETE", reason=reason))
    return result
