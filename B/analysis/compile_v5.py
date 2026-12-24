"""Compile approved format-2 contracts to a portable cloud and acceptance bundle."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import yaml
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "B"))
from analysis import v5


class StrictLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        value = super().construct_mapping(node, deep)
        if len(value) != len(node.value) or any(type(k) is not str for k in value):
            raise ValueError("duplicate or non-string key")
        return value


def read(path):
    return yaml.load(path.read_bytes(), Loader=StrictLoader)


def baseline(ref, key):
    directory = ROOT / "B/assets/contracts"
    for filename in (directory / "index.txt").read_text(encoding="utf8").splitlines():
        for old in read(directory / filename)["interfaces"]:
            if old["id"] == key and ref == f"{key}@{old['version']}":
                return old
    raise ValueError("unknown watch baseline")


def compile_item(item, assets, repo):
    Draft202012Validator(read(ROOT / "B/assets/v5/契约结构.schema.yml")).validate(item)
    key, version = item["id"], str(item["version"])
    binding = assets["bindings"][key + "@" + version]
    if repo != binding["repositoryId"] or not binding["entry"] or not binding["ruleId"]:
        raise ValueError("incorrect project binding")
    if len(set(binding["fixtures"])) != len(binding["fixtures"]):
        raise ValueError("duplicate fixture")
    old = baseline(binding["watchBaseline"], key) if "watchBaseline" in binding else {}
    watches = list(old.get("codeWatch", [])) + binding.get("codeWatch", [])
    if not watches or any(not all(w.get(k) for k in ("file", "symbol", "observation")) for w in watches):
        raise ValueError("missing source watches")
    schema = assets["schemas"][item["response"]["schema"]]
    runtime = {"contract": item, "schema": schema, "fixtures": {
        ref: assets["fixtures"][ref] for ref in binding["fixtures"]},
        "rules": {ref: assets["businessRules"][ref] for ref in item.get("businessRules", [])}}
    if "payload" in item:
        runtime["model"] = assets["payloadModels"][item["payload"]["model"]]
    v5.validate(runtime)
    # No test data, credentials or runtime origin in the cloud monitoring directory.
    trigger = {"id": key + ".change", "type": "mr-code-change", "enabled": True, "scope": "codeWatch"}
    cloud = {k: item[k] for k in ("id", "version", "title", "endpoint")}
    cloud.update(codeWatch=watches, alertTriggers=[trigger],
                 relatedSymbols=binding.get("relatedSymbols", old.get("relatedSymbols", [])),
                 product=binding.get("product", old.get("product", {"id": repo, "name": repo})))
    tracked = {}
    def collect(node, path):
        kinds = node.get("type", [])
        kind = next((k for k in kinds if k != "null"), None) if isinstance(kinds, list) else kinds
        if path and kind:
            tracked[path] = kind
        for name, child in node.get("properties", {}).items():
            collect(child, (path + "." if path else "") + name)
        if "items" in node:
            collect(node["items"], path + "[]")
    collect(schema, "")
    if len(tracked) > 50:
        raise ValueError("cloud tracking limit exceeded")
    cloud["shape"] = {"response": {"trackedFields": tracked}}
    scripts = []
    for dep in item.get("dependencies", []):
        resource = assets["resources"][dep["resource"]]
        if resource["source"] != "LOCAL_DIRECTORY":
            raise ValueError("unsupported resource source")
        affect = {"table": resource["table"], "keyColumns": resource["keys"],
                  "responseLocation": dep["affects"]}
        if "voucherTypes" in resource:
            affect["voucherTypes"] = resource["voucherTypes"]
        scripts.append({"id": dep["resource"].replace("@", ".v"), "source": resource["source"],
                        "file": resource["file"], "observation": dep["affects"], "affects": [affect]})
    if scripts:
        cloud["scriptWatch"] = scripts
    # Include the resolved contract fingerprint in the cloud's immutable version check.
    cloud["contractDigest"] = hashlib.sha256(encode(runtime)).hexdigest()
    rule = dict(ruleId=binding["ruleId"], ruleVersion=version, title=item["title"] + "变更预警",
                category="PRODUCT", source="INTERFACE_IMPACT", detectorId="mr-code-change." + key,
                detectorVersion=version, severity="INFO", triggerCondition="登记的接口源码发生变化",
                passCondition="登记的源码未变化", decision="按接口契约复核变更影响", examples=[], parameters={})
    return cloud, rule, runtime, binding["entry"]


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def compile_bundle(paths, assets_path, repo, required, output):
    assets = read(assets_path)
    entries, alerts, items, rules, monitors = {}, {}, [], [], []
    for path in paths:
        cloud, rule, runtime, entry = compile_item(read(path), assets, repo)
        key = cloud["id"]
        if key in entries or rule["ruleId"] in alerts:
            raise ValueError("duplicate interface or rule")
        entries[key] = entry
        alerts[rule["ruleId"]] = key
        rules.append(rule)
        monitors.append(cloud)
        contract = runtime.pop("contract")
        items.append(dict(contract, runtime=runtime))
    if not entries or not required or not all(required):
        raise ValueError("empty scope")
    data = encode({"formatVersion": 2, "interfaces": items})
    policy = dict(repositoryId=repo, entries=entries, alertRules=alerts, requiredRules=required,
                  contracts="resolved.json", bundleVersion=2, contractSha256=hashlib.sha256(data).hexdigest())
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        folder = Path(tmp) / "release"
        (folder / "contracts").mkdir(parents=True)
        (folder / "rules").mkdir()
        (folder / "contracts/interfaces.yml").write_bytes(encode({"formatVersion": 1, "interfaces": monitors}))
        (folder / "rules/interfaces.json").write_bytes(encode({"rules": rules}))
        (folder / "resolved.json").write_bytes(data)
        (folder / "impact.json").write_bytes(encode(policy))
        if output.exists():
            raise FileExistsError(output)
        folder.rename(output)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--repo", required=True)
    cli.add_argument("--required-rule", action="append", required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("contracts", nargs="+", type=Path)
    args = cli.parse_args()
    compile_bundle(args.contracts, args.assets, args.repo, args.required_rule, args.output)
