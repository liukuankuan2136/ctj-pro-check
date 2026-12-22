"""Inventory static entry reachability against a contract without changing the contract."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re

import yaml

if __package__:
    from . import graph
else:
    import graph


def owner(method):
    return method.split(":", 1)[0]


def outer(name):
    return name.partition("$")[0]


def symbol(row):
    # Source files in this contract use Maven's standard Java source layout.
    _, sep, rel = row["file"].partition("/src/main/java/")
    cls, _, method = row["symbol"].partition("#")
    if not sep or not rel.endswith("/" + cls + ".java"):
        raise ValueError("cannot resolve package for " + row["symbol"])
    return rel[:-5].replace("/", "."), method


def trace(parents, method):
    chain = []
    while method is not None:
        chain.append(method)
        method = parents[method]
    return chain[::-1]


def inventory(g, entry, rows):
    roots = {m for m, name in g.names.items() if entry in (m, name)}
    if len(roots) != 1:
        raise ValueError(f"expected one entry signature, got {len(roots)}")
    parents = g.paths(roots)
    # BFS iteration gives the shortest witness first. A referenced method may lack a body in the JAR.
    classes, methods, types = {}, {}, {}
    reached = []
    for method in parents:
        if method not in g.methods:
            continue
        reached.append(method)
        classes.setdefault(outer(owner(method)), method)
        methods.setdefault(g.names[method], method)
        for sig in g.methods[method]:
            for typename in re.findall(r"[\w.$]+", method.partition("(")[2] + "," + sig[1]):
                types.setdefault(outer(typename), method)
    declared = set(g.names.values())
    defined = {outer(owner(m)) for m in g.methods}
    referenced = [m for m in parents if m not in g.methods and outer(owner(m)) in defined]
    class_watch, method_watch = set(), set()
    matches = []
    for row in rows:
        cls, member = symbol(row)
        key = cls + ":" + member
        if member:
            method_watch.add(key)
            node = methods.get(key)
            exists = key in declared
        else:
            class_watch.add(cls)
            node = classes.get(cls)
            exists = cls in defined
        if node:
            status = "REACHABLE"
        elif not exists:
            status = "MISSING_DEFINITION"
        elif not member and cls in types:
            status, node = "TYPE_ONLY", types[cls]
        else:
            status = "NO_PATH"
        matches.append({"symbol": row["symbol"], "file": row["file"], "status": status,
                        "path": trace(parents, node) if node else []})

    candidates = defaultdict(list)
    for method in reached:
        cls = outer(owner(method))
        if cls not in class_watch and g.names[method] not in method_watch:
            candidates[cls].append(method)
    watched_owners = class_watch | {owner(m) for m in method_watch}
    additions = []
    for cls, nodes in candidates.items():
        additions.append({"class": cls, "partlyWatched": cls in watched_owners,
                          "methods": nodes, "shortestPath": trace(parents, nodes[0])})
    return {"entry": next(iter(roots)), "reachableMethods": len(reached),
            "reachableClasses": len(classes), "unresolvedTargets": len(parents) - len(reached),
            "referencesWithoutBodyInOwner": [trace(parents, m) for m in referenced],
            "watches": matches, "candidates": additions}


def main():
    root = Path(__file__).resolve().parents[2]
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--policy", type=Path, required=True)
    cli.add_argument("--jar", type=Path, required=True)
    cli.add_argument("--commit", required=True)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    policy = json.loads(args.policy.read_bytes())
    spec = root / policy["contracts"]
    document = yaml.safe_load(spec.read_bytes())
    if document["source"]["commit"] != args.commit:
        raise ValueError("contract and supplied build revision differ")
    digest = graph.digest(args.jar)
    g = graph.extract(args.jar, digest, root / "B/call-graph/target")
    report = {"commit": args.commit, "jarSha256": digest, "contractSha256": graph.digest(spec),
              "graph": g.summary(), "interfaces": {}}
    for item in document["interfaces"]:
        key = item["id"]
        report["interfaces"][key] = inventory(g, policy["entries"][key], item["codeWatch"])
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
