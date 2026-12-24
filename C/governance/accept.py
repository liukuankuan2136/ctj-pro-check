"""Independent, read-only CI replay. No credentials or scripts from a reviewed MR."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "B"))
from analysis import graph


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def cloud_run(run, manifest, asset):
    require(all(run[k] == manifest[k] for k in ("repositoryId", "baseSha", "headSha", "snapshotId", "mrIid")),
            "STALE_RUN")
    require(run["runId"] and run["engineVersion"] and run["snapshotId"], "MISSING_IDENTITY")
    required = set(asset["requiredRules"])
    require(required and all(isinstance(r, str) and r for r in required), "EMPTY_RULE_SET")
    coverage = [r for r in run["coverage"] if r["ruleId"] in required]
    hits = [row["ruleId"] for row in run["newHits"] if row["ruleId"] in required]
    executed = {r["ruleId"] for r in coverage if r["detectorExecuted"] and r["status"] in {"PASS", "HIT"}}
    incomplete = (run["status"] != "COMPLETE" or bool(required - executed)
                  or any(r["status"] not in {"PASS", "HIT", "NOT_TRIGGERED"} for r in coverage))
    return {"runId": run["runId"], "engineVersion": run["engineVersion"],
            "unverifiedRules": sorted(required - executed), "newViolations": sorted(hits),
            "status": "BLOCK" if hits else "INCOMPLETE" if incomplete else "PASS"}


def evaluate(args, report):
    from analysis import contracts
    raw = args.manifest.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == args.sha256, "UNTRUSTED_MANIFEST")
    manifest = json.loads(raw)
    for key, value in (("baseSha", args.base), ("headSha", args.head)):
        require(re.fullmatch("[a-f0-9]{40}|[a-f0-9]{64}", value) and manifest[key] == value, "STALE_REVISION")
    require(args.base != args.head, "IDENTICAL_REVISIONS")
    asset_data = args.policy.read_bytes()
    asset = json.loads(asset_data)
    require(asset["repositoryId"] == manifest["repositoryId"], "WRONG_REPOSITORY")
    contract_data = graph.contract_bytes(asset, ROOT, args.policy)
    items = contracts.load(contract_data)
    require(items.keys() == asset["entries"].keys(), "ENTRY_COVERAGE_MISMATCH")
    report.update({k: manifest[k] for k in ("repositoryId", "mrIid", "baseSha", "headSha", "snapshotId")})
    report.update(manifestSha256=args.sha256, policySha256=hashlib.sha256(asset_data).hexdigest(),
                  contractSha256=hashlib.sha256(contract_data).hexdigest())
    work = args.manifest.parent
    run_bytes = (work / manifest["run"]["file"]).read_bytes()
    require(hashlib.sha256(run_bytes).hexdigest() == manifest["run"]["sha256"], "STALE_RUN_FILE")
    run = json.loads(run_bytes)
    report["cloud"] = cloud_run(run, manifest, asset)
    report["runSha256"] = manifest["run"]["sha256"]
    if asset.get("bundleVersion") == 2 and "evasp.voucher.download-by-id" in items:
        source = os.environ.get("PC_PRODUCT_GIT")
        if not source:
            report["gaps"].append("MISSING_PRODUCT_GIT")
        else:
            try:
                from analysis import source_gate
                report["source"] = source_gate.evaluate(args.policy, Path(source), args.base, args.head)
            except Exception as exc:
                report["gaps"].append("SOURCE_ANALYSIS_" + type(exc).__name__)
    require(manifest["deployment"]["commit"] == args.head and
            manifest["deployment"]["sha256"] == manifest["head"]["sha256"], "STALE_DEPLOYMENT")
    report["environment"] = manifest["deployment"]["kind"]
    if report["environment"] != "integration":
        report["gaps"].append("NON_INTEGRATION_TARGET")
    target = ROOT / "B/call-graph/target"
    report["analyzerSha256"] = graph.fingerprint({
        str(p.relative_to(target)): graph.digest(p)
        for folder in ("classes", "dependency") for p in (target / folder).rglob("*") if p.is_file()})
    graphs = []
    for side in ("base", "head"):
        artifact = manifest[side]
        require(artifact["commit"] == manifest[side + "Sha"], "STALE_ARTIFACT")
        report[side + "JarSha256"] = artifact["sha256"]
        graphs.append(graph.extract(work / artifact["file"], artifact["sha256"], target))
    delta = report["impact"] = graph.compare(*graphs, asset["entries"])
    gaps = report["gaps"]
    if delta["missingEntries"]:
        gaps.append("MISSING_ENTRY")
    if delta["unmappedChanges"]:
        gaps.append("UNMAPPED_CHANGE")
    selected = {p["id"] for p in delta["paths"]}
    require(set(asset.get("alertRules", {}).values()) <= items.keys(), "UNKNOWN_ALERT_CONTRACT")
    # Source warnings can add coverage even for annotation-only or DTO changes.
    for hit in run["newHits"]:
        if hit["ruleId"] in asset.get("alertRules", {}):
            selected.add(asset["alertRules"][hit["ruleId"]])
    # The cloud records interface changes separately from developer findings.
    for alert in run.get("interfaceAlerts", []):
        key = alert["interfaceId"]
        if key in asset.get("alertRules", {}).values():
            if str(alert["contractVersion"]) != str(items[key]["version"]):
                gaps.append("ALERT_CONTRACT_VERSION_MISMATCH")
            selected.add(key)
    if not selected:
        gaps.append("NO_MATCHED_CASE")
    for key in sorted(selected):
        if asset.get("bundleVersion") == 2:
            version = str(items[key]["version"])
            if not any(asset["alertRules"].get(r["ruleId"]) == key
                       and r.get("activationStatus") == "READY"
                       and r.get("ruleVersion") == version and r.get("detectorVersion") == version
                       and r.get("detectorId") == "mr-code-change." + key for r in run["coverage"]):
                gaps.append("INACTIVE_CONTRACT_VERSION")
                continue
            impact = run.get("graphImpact", {})
            if impact.get("contractSha256", report["contractSha256"]) != report["contractSha256"]:
                gaps.append("GRAPH_CONTRACT_MISMATCH")
                continue
        report["cases"].extend(contracts.execute(items[key], manifest["fixtures"].get(key, {}), manifest["origin"]))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--manifest", type=Path, required=True)
    cli.add_argument("--policy", type=Path, required=True)
    for key in ("base", "head", "sha256"):
        cli.add_argument("--" + key, required=True)
    args = cli.parse_args()
    report = {"scope": "configured-rules-and-contracts", "cases": [], "gaps": []}
    try:
        evaluate(args, report)
    except Exception as exc:
        # Never expose request bodies, response data or local secrets in a shared CI log.
        code = str(exc) if type(exc) is ValueError and re.fullmatch("[A-Z_]+", str(exc)) else type(exc).__name__
        report["gaps"].append(code)
    states = [report.get("cloud", {}).get("status")] + [r["status"] for r in report["cases"]]
    if "source" in report:
        states.append(report["source"]["status"])
    if "BLOCK" in states:
        verdict = "BLOCK"
    elif "REVIEW" in states:
        verdict = "REVIEW"
    elif report["gaps"] or not report["cases"] or any(s != "PASS" for s in states):
        verdict = "INCOMPLETE"
    else:
        verdict = "PASS"
    report["verdict"] = verdict
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    return {"PASS": 0, "BLOCK": 1, "INCOMPLETE": 2, "REVIEW": 3}[verdict]


if __name__ == "__main__":
    sys.exit(main())
