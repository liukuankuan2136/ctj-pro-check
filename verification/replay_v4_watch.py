"""Replay one v4 blind spot locally with trusted source and an isolated Maven build."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
import time
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "B"), str(ROOT / "B/demo")]
from analysis import graph
from analysis.audit_watch import inventory
from init import git, write
from verify import Cloud, HOOK, require

CLASS = "com.ctjsoft.evasp.voucher.common.constant.VoucherFieldUniformConfig"
FILE = "evasp/evasp-voucher/src/main/java/" + CLASS.replace(".", "/") + ".java"
RULE = "API-01.voucher-download-change"
PROBE = """import com.ctjsoft.evasp.voucher.common.constant.VoucherFieldUniformConfig;
public class Probe {
    public static void main(String[] args) {
        for (String value : args)
            System.out.println(VoucherFieldUniformConfig.convertDataType("transactionAmountInFigures", value));
    }
}
"""


def run_cloud(repo_root, source, revision, mutation, control, jars, policy, use_v5):
    def change(repo, content, number):
        write(repo, FILE, content)
        git(repo, "add", FILE)
        git(repo, "-c", "commit.gpgsign=false", "commit", "-qm", "Isolated control " + str(number), stage=number)
        require(git(repo, "diff", "--name-only", revision, "HEAD") == FILE, "unexpected changed files")
        return git(repo, "rev-parse", "HEAD")

    def initialize(repo):
        git(repo.parent, "clone", "--shared", "--no-checkout", "-q", str(source), str(repo))
        git(repo, "update-ref", "refs/heads/main", revision)
        git(repo, "symbolic-ref", "HEAD", "refs/heads/demo/review")
        git(repo, "update-ref", "HEAD", revision)
        git(repo, "read-tree", revision)
        return revision, change(repo, mutation, 1)

    # Only the isolated demo repository ID differs from the deployed policy.
    version = "5" if use_v5 else "4"
    config = repo_root / "impact.json"
    if use_v5:
        from analysis.compile_v5 import compile_bundle
        assets = ROOT / "B/assets/v5"
        config = repo_root / "v5/impact.json"
        compile_bundle([assets / "凭证下载.yml"], assets / "配套资产示例.yml",
                       policy["repositoryId"], policy["requiredRules"], config.parent)
        compiled = json.loads(config.read_bytes())
        require(compiled["entries"] == policy["entries"], "entry binding changed")
        policy = compiled
    config.write_text(json.dumps(dict(policy, repositoryId="repo-demo")), encoding="utf-8")
    app = Cloud(repo_root, initializer=initialize, extra_environment={
        "PROCHECK_INTERFACE_DIR": str(config.parent) if use_v5 else "",
        "PROCHECK_GRAPH_POLICY": str(config),
        "PROCHECK_GRAPH_WORKER": str(ROOT / "B/analysis/mr_impact.py"),
        "PROCHECK_GRAPH_PYTHON": sys.executable,
        "PROCHECK_GRAPH_WAIT_SECONDS": "10",
        "PROCHECK_GRAPH_ARTIFACTS": str(repo_root)})
    for sha, jar in zip((app.base, app.head), jars):
        folder = repo_root / sha
        folder.mkdir()
        shutil.copyfile(jar, folder / "application.jar")
        (folder / ("manifest.json" if sha == app.base else "pending.json")).write_text(json.dumps({
            "repositoryId": "repo-demo", "commit": sha, "sha256": graph.digest(jar)}), encoding="utf-8")
    observations = []
    try:
        app.start()
        app.publish(app.snapshot(), [{"ruleId": RULE, "ruleVersion": version, "enabled": True,
                                      "recipientRole": "DEVELOPER"}])
        for number, expected in enumerate(([], ["VoucherFieldUniformConfig#convertDataType"])):
            head = change(app.repo, control, 2) if number else app.head
            event = {"object_kind": "merge_request", "project": {"id": 1}, "object_attributes": {"iid": 1}}
            queued = app.call("/integrations/gitlab/webhook", None, "POST", event, expected=202,
                              headers={"X-Gitlab-Token": HOOK, "X-Gitlab-Event": "Merge Request Hook"})
            run = app.runtime(queued)
            require((run["baseSha"], run["headSha"], run["status"]) == (revision, head, "COMPLETE"), "wrong run")
            if not number:
                require(run["graphImpact"]["status"] == "PENDING", "must wait for the candidate manifest")
                time.sleep(2)
                (repo_root / head / "pending.json").rename(repo_root / head / "manifest.json")
            alerts = [x["symbol"] for x in run.get("interfaceAlerts", [])]
            coverage = [r["status"] for r in run["coverage"] if r["ruleId"] == RULE and r["moduleKey"] == "root"]
            require(alerts == expected and coverage == (["HIT"] if number else ["PASS"]), (alerts, coverage))
            deadline = time.monotonic() + 530
            while run["graphImpact"]["status"] == "PENDING" and time.monotonic() < deadline:
                time.sleep(1)
                run = app.call("/runs/" + run["runId"])
            impact = run["graphImpact"]
            if number:
                require(impact["status"] == "MISSING_ARTIFACT", impact)
            else:
                require(impact["status"] == "ANALYZED" and impact["pathCount"] == 2, impact)
                require(impact["artifactSha256"] == dict(zip(("base", "head"), map(graph.digest, jars))), impact)
                require([p["version"] for p in impact["paths"]] == ["base", "head"], impact)
                require(all(p["contractVersion"] == version and p["ruleId"] == RULE
                            and p["path"][-1] == CLASS + ":getDateTypeMap()" for p in impact["paths"]), impact)
            observations.append({"runId": run["runId"], "headSha": head, "alerts": alerts,
                                 "rootStatus": coverage[0], "graphImpact": impact})
    finally:
        app.stop()
    return observations


def replay(args, tmp):
    policy = json.loads((ROOT / "B/assets/evcsp/impact.json").read_bytes())
    spec = ROOT / policy["contracts"]
    doc = yaml.safe_load(spec.read_bytes())
    revision = doc["source"]["commit"]
    item, = doc["interfaces"]
    require(item["version"] == 4 and git(args.source, "rev-parse", "HEAD") == revision, "wrong source revision")
    original = subprocess.check_output(["git", "-C", str(args.source), "show", revision + ":" + FILE])
    key = b'"transactionAmountInFigures", TYPE_AMOUNT'
    require(original.count(key) == 1, "unexpected mapping")
    mutation = original.replace(key, b'"transactionAmountInFigures_TEST_ONLY", TYPE_AMOUNT')
    control = original.replace(b"if (value == null)", b"if (value == null || key == null)", 1)
    require(control != original, "control did not change the source")

    java, javac = [str(args.jdk8 / "bin" / name) for name in ("java", "javac")]
    changed = tmp / Path(FILE).name
    changed.write_bytes(mutation)
    (tmp / "Probe.java").write_text(PROBE, encoding="utf-8")
    subprocess.run([javac, "-proc:none", "-g", "-encoding", "UTF-8", "-cp", str(args.jar),
                    "-d", str(tmp), str(changed), str(tmp / "Probe.java")], check=True)
    test = tmp / "mutant.jar"
    entry = CLASS.replace(".", "/") + ".class"
    with ZipFile(args.jar) as before, ZipFile(test, "x") as after:
        require(before.namelist().count(entry) == 1, "missing or duplicate class")
        for info in before.infolist():
            after.writestr(info, (tmp / entry).read_bytes() if info.filename == entry else before.read(info))
    # The JAR must precede tmp on the classpath, otherwise the mutant shadows the baseline.
    inputs = ["CNY 113.00", "113.00"]
    results = [subprocess.check_output([java, "-cp", os.pathsep.join([str(jar), str(tmp)]),
                                        "Probe", *inputs], text=True, timeout=30).splitlines()
               for jar in (args.jar, test)]
    require(results == [["113.00", "113.00"], ["CNY 113.00", "113.00"]], results)
    observations = run_cloud(tmp, args.source, revision, mutation, control, (args.jar, test), policy, args.v5)
    base, head = [graph.extract(jar, graph.digest(jar), ROOT / "B/call-graph/target") for jar in (args.jar, test)]
    delta = graph.compare(base, head, policy["entries"])
    require(delta["changedMethods"] == [CLASS + ":getDateTypeMap()"], delta["changedMethods"])
    require([r["version"] for r in delta["paths"]] == ["base", "head"], "missing impact path")
    require([p["path"] for p in observations[0]["graphImpact"]["paths"]] ==
            [p["path"] for p in delta["paths"]], "cloud paths differ from standalone graph")
    key = item["id"]
    audit = inventory(base, policy["entries"][key], item["codeWatch"])
    return {"commit": revision, "jarSha256": graph.digest(args.jar),
            "contractSha256": observations[0]["graphImpact"]["contractSha256"],
            "graph": base.summary(), "interfaces": {key: audit},
            "control": {"inputs": inputs, "base": results[0], "mutation": results[1], "cloud": observations,
                        "changedMethods": delta["changedMethods"], "paths": delta["paths"]}}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("source", "jar", "jdk8", "output"):
        cli.add_argument("--" + field, type=Path, required=True)
    cli.add_argument("--v5", action="store_true", help="Replay using the compiled format-2 bundle")
    args = cli.parse_args()
    with TemporaryDirectory(prefix="v4-") as temp:
        result = replay(args, Path(temp))
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Webhook verified: direct watch PASS, both graph paths matched, missing control artifact reported.")
