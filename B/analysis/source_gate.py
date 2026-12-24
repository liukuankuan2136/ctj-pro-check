"""Read Java declarations at immutable product revisions. Never run product code."""
import argparse
import json
from pathlib import Path
import re
import subprocess

import javalang
import yaml
from javalang import tree as jt

from . import contracts, graph


VOUCHER = "evasp.voucher.download-by-id"


def read_classes(repo, sha, paths):
    if not re.fullmatch("[a-f0-9]{40}|[a-f0-9]{64}", sha):
        raise ValueError("INVALID_REVISION")
    classes = {}
    for name, path in paths.items():
        raw = subprocess.check_output(["git", "-C", str(repo), "cat-file", "blob", sha + ":" + path],
                                      timeout=20, stderr=subprocess.DEVNULL)
        unit = javalang.parse.parse(raw.decode("utf-8-sig"))
        classes[name], = [t for t in unit.types if t.name == name]
    return classes


def annotation(node, name):
    return next((a.element for a in node.annotations if a.name.split(".")[-1] == name), None)


def literal(node):
    if not isinstance(node, jt.Literal):
        raise ValueError("UNSUPPORTED_EXPRESSION")
    return json.loads(node.value)


def calls(node, name):
    return [c for _, c in node.filter(jt.MethodInvocation) if c.member == name]


def inspect(classes, item, capability, binding):
    checks = {}

    def check(key, node, expected, actual, level="BLOCK"):
        checks[key] = dict(line=node.position.line, expected=expected, actual=actual,
                           status="PASS" if expected == actual else level)

    def method(cls, name, param=None):
        result, = [m for m in classes[cls].methods if m.name == name and
                   (param is None or m.parameters[0].type.name == param)]
        return result

    def fields(cls):
        return {d.name: f for f in classes[cls].fields for d in f.declarators}

    ctl = classes[binding["controller"]]
    entry = method(ctl.name, binding["method"])
    path = literal(annotation(ctl, "RequestMapping")).rstrip("/") + "/" + literal(
        annotation(entry, "PostMapping")).lstrip("/")
    expected = item["endpoint"]["path"] if capability == "download" else binding["path"]
    check("endpoint", entry, expected, path)

    def uses(node, name, arg):
        return any(any(isinstance(a, jt.MethodInvocation) and a.member == arg
                       for a in c.arguments) for c in calls(node, name))

    batch = capability == "batch"
    query = method("VoucherInfoManagerImpl", "selectByVouIds" if batch else "selectDetail")
    for key, getter in (("excludeDraft", "getIsDraft"), ("deleted", "getIsDeleted"), ("org", "getOrgId")):
        clauses = [c for c in calls(query, "eq") if any(isinstance(a, jt.MethodReference)
                   and a.method.member == getter for a in c.arguments)]
        check("query." + key, query, True, bool(clauses))
    if capability != "detail":
        download = method("FileServiceImpl", "downloadFile", "String")
        check("file.bytes", download, True, bool(calls(download, "setBytes")), "INCOMPLETE")
    if batch:
        mime, = calls(entry, "setContentType")
        check("batch.mime", mime, "application/zip", literal(mime.arguments[0]))
        check("batch.write", entry, True, uses(entry, "write", "getBytes"), "INCOMPLETE")
        check("batch.permission", entry, True, any(a.name == "FunPermAnno" for a in entry.annotations))
        build = method("VoucherDownloadBizServiceImpl", "generateDownLoadFile")
        check("batch.ids", build, True, all(uses(build, n, "getVouIds")
              for n in ("listFileByVouId", "selectByVouIds")))
        check("batch.group", build, True, uses(build, "get", "getVouId"))
        # Calling selectByVouIds(null, ids) disables its conditional org predicate.
        lookup, = calls(build, "selectByVouIds")
        if getattr(lookup.arguments[0], "value", "") == "null":
            check("query.org", lookup, "verified scope", "null org argument", "INCOMPLETE")
        return checks

    mapping, = [m for m in classes["VoucherFieldUniformUtil"].methods
                if m.name == "convert" and len(m.parameters) == 3]
    keys = [literal(c.arguments[0]) for c in calls(mapping, "put") if c.qualifier == "mapping"
            and getattr(c.arguments[1], "member", None) == "details"]
    check("payload.details", mapping, ["items"], keys)
    if capability == "detail":
        check("detail.lookup", entry, True, bool(calls(entry, "queryEvoucherDetial")))
        check("detail.response", entry, True, any(c.qualifier == "R" and
              getattr(c.arguments[0], "member", None) == "detailDTO" for c in calls(entry, "ok")),
              "INCOMPLETE")
        return checks
    field = fields("EVoucherFileQueryDTO")["filter"]
    values = item["request"]["body"]["filter"]["documentedValues"]
    bounds = {e.name: literal(e.value) for e in annotation(field, "Range") or []}
    allowed = [v for v in values if bounds.get("min", v) <= v <= bounds.get("max", v)]
    validated = any(a.name in ("Valid", "Validated") for a in entry.parameters[0].annotations)
    check("filter.range", field, values, allowed, "BLOCK" if validated else "INCOMPLETE")

    props = item["runtime"]["schema"]["properties"]["data"]["properties"]
    model = classes["EVoucherFileVO"]
    declared = fields(model.name)
    for name in ("vouType", "jsonData"):
        f = declared.get(name)
        types = props[name]["type"]
        expected, = [t for t in types if t != "null"] if isinstance(types, list) else [types]
        actual = {"String": "string", "Integer": "integer"}.get(f.type.name, f.type.name) if f else None
        check("data." + name, f or model, expected, actual)

    process = method("EVoucherService", "processVoucher")
    for prop, setter in (("jsonData", "setJsonData"), ("files", "setFiles")):
        required = [a["when"]["equals"] for a in item["assertions"]
                    if a.get("when", {}).get("path") == "/body/filter"
                    and any(c["path"] == "/data/" + prop and c["op"] == "notEmpty"
                            for c in a["checks"])]
        branches = [b for _, b in process.filter(jt.IfStatement)
                    if calls(b.then_statement, setter) or
                    (prop == "jsonData" and calls(b.then_statement, "queryEvoucherDetial"))]
        branch, = branches
        cond = branch.condition
        if (not isinstance(cond, jt.BinaryOperation) or cond.operator not in ("==", "!=")
                or getattr(cond.operandl, "member", None) != "getFilter" or branch.else_statement):
            raise ValueError("UNKNOWN_FILTER_BRANCH")
        n = literal(cond.operandr)
        check("filter." + prop, branch, required,
              [v for v in values if (v == n) == (cond.operator == "==")])
    builder, = [c for c in calls(process, "builder") if c.qualifier == "EncryptFileInfo"]
    assigned = {c.member for c in builder.selectors if isinstance(c, jt.MethodInvocation) and c.arguments}
    for name in props["files"]["items"]["required"]:
        check("files." + name, builder, True, name in assigned)

    # Product invariants for this adapter. Keep ambiguous payload changes for review.
    query = method("VoucherFileServiceImpl", "listFileByVouId")
    operators = [c.member for op in ("in", "notIn") for c in calls(query, op)
                 if getattr(c.arguments[-1], "member", None) == "notInFileType"]
    check("files.exclude", query, ["notIn"], operators, "BLOCK" if operators == ["in"] else "INCOMPLETE")
    download = method("FileServiceImpl", "downloadFile", "String")
    digest, = calls(download, "setMd5")
    source = getattr(digest.arguments[0], "member", None)
    check("files.digestSource", digest, "getFileSummary", source,
          "BLOCK" if source == "getId" else "INCOMPLETE")
    lookup = method("EVoucherService", "getVoucherInfo")
    org, = [c for c in calls(lookup, "eq") if any(isinstance(a, jt.MethodReference)
            and a.method.member == "getOrgId" for a in c.arguments)]
    check("query.conditionalOrg", org, True, len(org.arguments) == 3, "INCOMPLETE")
    parse = method("GwVouIdUtil", "getVouId")
    separators = [c.member for _, c in parse.filter(jt.MethodInvocation)
                  if c.member in ("lastIndexOf", "indexOf") and literal(c.arguments[0]) == "_"]
    check("query.idSeparator", parse, ["lastIndexOf"], separators,
          "BLOCK" if separators == ["indexOf"] else "INCOMPLETE")
    payload = fields("VoucherInfoExternalVO")
    status = payload["useStatus"]
    check("payload.useStatus", status, "Integer", status.type.name, "INCOMPLETE")
    entry_status = payload["entryStatus"]
    alias = annotation(entry_status, "JsonProperty")
    check("payload.entryStatus", entry_status, "entryStatus", literal(alias) if alias else "entryStatus",
          "INCOMPLETE")
    return checks


def evaluate(policy_file, repo, base, head):
    policy = json.loads(policy_file.read_bytes())
    items = contracts.load(graph.contract_bytes(policy, None, policy_file))
    item = items[VOUCHER]
    if item["version"] != 5 or policy["bundleVersion"] != 2:
        raise ValueError("UNSUPPORTED_SOURCE_CONTRACT")
    monitors = json.loads((policy_file.parent / "contracts/interfaces.yml").read_bytes())
    monitor, = [m for m in monitors["interfaces"] if m["id"] == VOUCHER and m["version"] == 5]
    names = {"EVoucherController", "EVoucherFileQueryDTO", "EVoucherFileVO", "EVoucherService",
             "VoucherFileServiceImpl", "FileServiceImpl", "VoucherInfoManagerImpl", "GwVouIdUtil",
             "VoucherInfoExternalVO", "VoucherFieldUniformUtil"}
    paths = {Path(w["file"]).stem: w["file"] for w in monitor["codeWatch"] if Path(w["file"]).stem in names}
    registry = Path(__file__).resolve().parents[1] / "assets/evcsp/capabilities.yml"
    spec = yaml.safe_load(registry.read_bytes())
    paths.update(spec["sources"])
    before, after = [read_classes(repo, sha, paths) for sha in (base, head)]
    results = {}
    for name, binding in spec["capabilities"].items():
        try:
            old, new = [inspect(snapshot, item, name, binding) for snapshot in (before, after)]
            if set(binding["rules"]) != set(new) or old.keys() != new.keys():
                raise ValueError("RULE_COVERAGE")
            for key, row in new.items():
                row["base"] = old[key]["actual"]
                row["changed"] = row["base"] != row["actual"]
                if row["status"] != "PASS":
                    if old[key]["status"] != "PASS":
                        row["status"] = "INCOMPLETE"
                    elif key in spec["review"]:
                        row["status"] = "REVIEW"
        except (ValueError, AttributeError, IndexError, KeyError, TypeError) as exc:
            new = {"coverage": dict(status="INCOMPLETE", reason=type(exc).__name__)}
        results[name] = dict(title=binding["title"], path=binding["path"], checks=new,
                             status=verdict(row["status"] for row in new.values()))
    return dict(baseSha=base, headSha=head, interfaceId=VOUCHER, checks=results["download"]["checks"],
                registrySha256=graph.digest(registry), capabilities=results,
                status=verdict(r["status"] for r in results.values()))


def verdict(states):
    found = set(states)
    return next((s for s in ("BLOCK", "REVIEW", "INCOMPLETE") if s in found),
                "PASS" if found == {"PASS"} else "INCOMPLETE")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("policy", type=Path)
    parser.add_argument("repo", type=Path)
    parser.add_argument("base")
    parser.add_argument("head")
    args = parser.parse_args()
    try:
        result = evaluate(args.policy, args.repo, args.base, args.head)
    except Exception as exc:
        result = dict(status="INCOMPLETE", reason=type(exc).__name__)
    print(json.dumps(result, indent=2))
    raise SystemExit({"BLOCK": 1, "INCOMPLETE": 2, "REVIEW": 3, "PASS": 0}[result["status"]])
