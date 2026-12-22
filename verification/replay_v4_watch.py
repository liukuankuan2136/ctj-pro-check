"""Replay one v4 blind spot locally with trusted source and an isolated Maven build."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "B"), str(ROOT / "B/demo")]
from analysis import graph
from analysis.audit_watch import inventory
from init import git, write
from verify import Cloud, require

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


def run_cloud(repo_root, source, revision, mutation, control):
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

    app = Cloud(repo_root, initializer=initialize)
    observations = []
    try:
        app.start()
        app.publish(app.snapshot(), [{"ruleId": RULE, "ruleVersion": "4", "enabled": True,
                                      "recipientRole": "DEVELOPER"}])
        for number, expected in enumerate(([], ["VoucherFieldUniformConfig#convertDataType"])):
            head = change(app.repo, control, 2) if number else app.head
            run = app.runtime(app.scan())
            require((run["baseSha"], run["headSha"], run["status"]) == (revision, head, "COMPLETE"), "wrong run")
            alerts = [x["symbol"] for x in run.get("interfaceAlerts", [])]
            coverage = [r["status"] for r in run["coverage"] if r["ruleId"] == RULE and r["moduleKey"] == "root"]
            require(alerts == expected and coverage == (["HIT"] if number else ["PASS"]), (alerts, coverage))
            observations.append({"runId": run["runId"], "headSha": head, "alerts": alerts, "rootStatus": coverage[0]})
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
    observations = run_cloud(tmp, args.source, revision, mutation, control)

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
    base, head = [graph.extract(jar, graph.digest(jar), ROOT / "B/call-graph/target") for jar in (args.jar, test)]
    delta = graph.compare(base, head, policy["entries"])
    require(delta["changedMethods"] == [CLASS + ":getDateTypeMap()"], delta["changedMethods"])
    require([r["version"] for r in delta["paths"]] == ["base", "head"], "missing impact path")
    key = item["id"]
    audit = inventory(base, policy["entries"][key], item["codeWatch"])
    return {"commit": revision, "jarSha256": graph.digest(args.jar), "contractSha256": graph.digest(spec),
            "graph": base.summary(), "interfaces": {key: audit},
            "control": {"inputs": inputs, "base": results[0], "mutation": results[1], "cloud": observations,
                        "changedMethods": delta["changedMethods"], "paths": delta["paths"]}}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("source", "jar", "jdk8", "output"):
        cli.add_argument("--" + field, type=Path, required=True)
    args = cli.parse_args()
    with TemporaryDirectory(prefix="v4-") as temp:
        result = replay(args, Path(temp))
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Reproduced: direct watch PASS, control HIT, both graphs reached the changed method.")
