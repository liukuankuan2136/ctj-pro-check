"""Read-only MR impact worker. All inputs except commit IDs come from trusted deployments."""
import hashlib
import json
from pathlib import Path
import re
import sys

import yaml

if __package__:
    from . import graph
else:
    import graph

ROOT = Path(__file__).resolve().parents[2]


def artifact(directory, repo, commit):
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
        raise ValueError("invalid revision")
    folder = directory / commit
    manifest = json.loads((folder / "manifest.json").read_bytes())
    sha = manifest["sha256"]
    if (manifest["repositoryId"] != repo or manifest["commit"] != commit
            or not re.fullmatch("[0-9a-f]{64}", sha)):
        raise ValueError("artifact binding mismatch")
    return folder / "application.jar", sha


def analyze(policy, directory, repo, base, head, active, policy_file=None):
    if repo != policy["repositoryId"]:
        raise ValueError("repository mismatch")
    contents = graph.contract_bytes(policy, ROOT, policy_file)
    interfaces = {i["id"]: i for i in yaml.safe_load(contents)["interfaces"]}
    bindings = {}
    skipped = []
    for rule, key in policy["alertRules"].items():
        item = interfaces[key]
        version = str(item["version"])
        if [rule, version, "mr-code-change." + key, version] in active:
            bindings[key] = {"ruleId": rule, "contractVersion": version, "title": item["title"]}
        else:
            skipped.append(key)
    if not bindings:
        return {"status": "NO_BINDING", "skipped": skipped}
    try:
        jars = [artifact(directory, repo, sha) for sha in (base, head)]
        if any(not path.is_file() for path, _ in jars):
            raise FileNotFoundError
    except FileNotFoundError:
        return {"status": "MISSING_ARTIFACT"}
    graphs = [graph.extract(path, sha, ROOT / "B/call-graph/target") for path, sha in jars]
    delta = graph.compare(*graphs, {k: policy["entries"][k] for k in bindings})
    paths = delta["paths"]
    gaps = skipped or delta["missingEntries"] or delta["unmappedChanges"]
    # Keep a witness per interface and version even when a large refactor hits the display limit.
    witnesses = {}
    extra = []
    for row in paths:
        key = row["id"], row["version"]
        if key not in witnesses:
            witnesses[key] = row
        elif len(extra) < 50:
            extra.append(row)
    selected = list(witnesses.values()) + extra[:max(0, 50 - len(witnesses))]
    return {"status": "PARTIAL" if gaps else "ANALYZED",
            "contractSha256": hashlib.sha256(contents).hexdigest(),
            "policySha256": graph.fingerprint(policy),
            "artifactSha256": dict(zip(("base", "head"), [sha for _, sha in jars])),
            "changedCount": len(delta["changedMethods"]), "pathCount": len(paths),
            "missingEntries": delta["missingEntries"], "skipped": skipped,
            "unmappedCount": len(delta["unmappedChanges"]),
            "unmappedSample": delta["unmappedChanges"][:10],
            "paths": [{**p, **bindings[p["id"]]} for p in selected]}


if __name__ == "__main__":
    policy_file, directory, repo, base, head, output = sys.argv[1:]
    report = analyze(json.loads(Path(policy_file).read_bytes()), Path(directory),
                     repo, base, head, json.load(sys.stdin), policy_file)
    Path(output).write_text(json.dumps(report), encoding="utf-8")
