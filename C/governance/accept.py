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

DEFAULT_ADAPTER = ROOT / "B/assets/evcsp/acceptance-adapter.json"


def load_adapter(args, manifest):
    """Load the protected B adapter; missing configuration is an explicit gap."""
    explicit = getattr(args, "adapter", None)
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    elif os.environ.get("PC_ACCEPTANCE_ADAPTER"):
        candidates.append(Path(os.environ["PC_ACCEPTANCE_ADAPTER"]))
    else:
        local = args.policy.resolve().parent / "acceptance-adapter.json"
        if local.is_file():
            candidates.append(local)
        if DEFAULT_ADAPTER.is_file():
            candidates.append(DEFAULT_ADAPTER)
    if not candidates:
        return None, ["MISSING_ACCEPTANCE_ADAPTER"]
    path = candidates[0]
    if not path.is_file():
        return None, ["MISSING_ACCEPTANCE_ADAPTER"]
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None, ["INVALID_ACCEPTANCE_ADAPTER"]
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("repositories"), dict):
        return None, ["INVALID_ACCEPTANCE_ADAPTER"]
    return data, []


def _source_gate_checker(policy, repo, base, head, interface_id, check):
    from analysis import source_gate
    return source_gate.evaluate(policy, repo, base, head)


def _knowledge_baseline_checker(policy, repo, base, head, interface_id, check):
    from analysis import knowledge_baseline
    baseline = check.get("baseline")
    if not baseline:
        raise ValueError("MISSING_BASELINE_CONFIG")
    baseline_path = Path(baseline)
    if not baseline_path.is_absolute():
        baseline_path = ROOT / baseline_path
    return knowledge_baseline.compare(baseline_path, repo, base, head, interface_id=interface_id)


CHECKER_REGISTRY = {
    "source_gate": _source_gate_checker,
    "knowledge_baseline": _knowledge_baseline_checker,
}


def run_source_checks(args, asset, items, report, manifest):
    adapter, adapter_gaps = load_adapter(args, manifest)
    report["gaps"].extend(adapter_gaps)
    if adapter is None:
        return
    repo_config = adapter.get("repositories", {}).get(manifest["repositoryId"], {})
    checks = repo_config.get("sourceChecks", []) if isinstance(repo_config, dict) else []
    if not isinstance(checks, list):
        report["gaps"].append("INVALID_ACCEPTANCE_ADAPTER")
        return
    source = os.environ.get("PC_PRODUCT_GIT")
    results = []
    for check in checks:
        if not isinstance(check, dict) or not check.get("interfaceId") or not check.get("checker"):
            report["gaps"].append("INVALID_ACCEPTANCE_CONFIG")
            continue
        if check["interfaceId"] not in items:
            continue
        if "bundleVersion" in check and str(asset.get("bundleVersion")) != str(check["bundleVersion"]):
            continue
        name = str(check["checker"])
        checker = CHECKER_REGISTRY.get(name)
        if checker is None:
            report["gaps"].append("UNKNOWN_CHECKER_" + re.sub("[^A-Za-z0-9_]", "_", name).upper())
            continue
        if check.get("requiresProductGit", True):
            if not source:
                report["gaps"].append("MISSING_PRODUCT_GIT")
                continue
            try:
                result = checker(args.policy, Path(source), getattr(args, "base", None), getattr(args, "head", None),
                                 check["interfaceId"], check)
            except Exception as exc:
                report["gaps"].append("SOURCE_ANALYSIS_" + type(exc).__name__)
                continue
        else:
            result = {"status": "INCOMPLETE", "reason": "PRODUCT_GIT_REQUIRED"}
        entry = {"interfaceId": check["interfaceId"], "checker": name, "result": result}
        results.append(entry)
        result_key = check.get("resultKey")
        if result_key:
            if result_key in report and isinstance(report[result_key], dict):
                report["gaps"].append("DUPLICATE_SOURCE_CHECK_KEY")
            else:
                report[result_key] = result
    if results:
        report["sources"] = results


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
    run_source_checks(args, asset, items, report, manifest)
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
    if getattr(args, "evidence_plan", None):
        if not getattr(args, "evidence_manifest", None):
            raise ValueError("MISSING_EVIDENCE_MANIFEST")
        sys.path.insert(0, str(ROOT / "C/governance"))
        import evidence_review
        plan = json.loads(Path(args.evidence_plan).read_bytes())
        evidence_file = getattr(args, "evidence_file", None)
        if evidence_file is None:
            evidence_manifest = json.loads(Path(args.evidence_manifest).read_bytes())
            evidence_file = Path(evidence_manifest["evidence"]["file"])
            if not evidence_file.is_absolute():
                evidence_file = Path(args.evidence_manifest).resolve().parent / evidence_file
        evidence_bytes = Path(evidence_file).read_bytes()
        ev_manifest = json.loads(Path(args.evidence_manifest).read_bytes()) if getattr(args, "evidence_manifest", None) else None
        report["evidenceReview"] = evidence_review.review(
            plan, json.loads(evidence_bytes), manifest=ev_manifest,
            trusted_run_id=getattr(args, "evidence_run_id", None),
            evidence_sha256=hashlib.sha256(evidence_bytes).hexdigest())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--manifest", type=Path, required=True)
    cli.add_argument("--policy", type=Path, required=True)
    cli.add_argument("--adapter", type=Path)
    cli.add_argument("--evidence-plan", type=Path)
    cli.add_argument("--evidence-manifest", type=Path)
    cli.add_argument("--evidence-file", type=Path)
    cli.add_argument("--evidence-sha256")
    cli.add_argument("--evidence-run-id")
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
    for source_entry in report.get("sources", []):
        states.append(source_entry["result"]["status"])
    if not report.get("sources") and isinstance(report.get("source"), dict):
        states.append(report["source"]["status"])
    if isinstance(report.get("evidenceReview"), dict):
        evidence_verdict = report["evidenceReview"].get("verdict")
        if evidence_verdict in {"PASS", "BLOCK", "REVIEW"}:
            states.append(evidence_verdict)
        else:
            report["gaps"].append("EVIDENCE_REVIEW_INCOMPLETE")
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
