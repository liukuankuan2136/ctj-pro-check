"""JACG 4.2.0 bytecode snapshots and bidirectional reachability."""
from collections import defaultdict, deque
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def contract_bytes(policy, root, policy_file=None):
    if "bundleVersion" not in policy:
        return (root / policy["contracts"]).read_bytes()
    if policy["bundleVersion"] != 2 or policy["contracts"] != "resolved.json":
        raise ValueError("UNKNOWN_BUNDLE")
    data = (Path(policy_file).resolve().parent / "resolved.json").read_bytes()
    if hashlib.sha256(data).hexdigest() != policy["contractSha256"]:
        raise ValueError("CONTRACT_DIGEST_MISMATCH")
    return data


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass
class Graph:
    methods: dict
    names: dict
    edges: set

    def summary(self):
        return {"methods": len(self.methods), "edges": len(self.edges),
                "graphSha256": fingerprint([self.methods, sorted(self.edges)])}

    def paths(self, seeds, reverse=False):
        # One shortest witness per reachable method. Do not enumerate cycles or all paths.
        links = defaultdict(set)
        for caller, callee in self.edges:
            src, dst = (callee, caller) if reverse else (caller, callee)
            links[src].add(dst)
        queue = deque(sorted(seeds))
        parent = dict.fromkeys(queue)
        while queue:
            current = queue.popleft()
            for neighbor in sorted(links[current]):
                if neighbor not in parent:
                    parent[neighbor] = current
                    queue.append(neighbor)
        return parent


def extract(jar, expected, target):
    if digest(jar) != expected:
        raise ValueError("artifact digest mismatch")
    cp = os.pathsep.join(str(target / part) for part in ("classes", "dependency/*"))
    with tempfile.TemporaryDirectory(prefix="procheck-graph-") as tmp:
        output = Path(tmp) / "graph"
        subprocess.run(["java", "-Xmx1g", "-Dfile.encoding=UTF-8", "-cp", cp, "com.procheck.graph.Extract",
                        str(jar.resolve()), str(output)], cwd=tmp, check=True, timeout=240,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if digest(jar) != expected:
            raise ValueError("artifact changed during analysis")
        methods, names, edges = defaultdict(list), {}, set()
        with (output / "methods.tsv").open(encoding="utf-8") as rows:
            for line in rows:
                signature, name, *fields = line.rstrip("\n").split("\t")
                names[signature] = name
                methods[signature].append(fields)  # bridge methods may differ only in return type
        if not methods:
            raise ValueError("no analyzable methods")
        with (output / "edges.tsv").open(encoding="utf-8") as rows:
            for line in rows:
                caller, callee = line.rstrip("\n").split("\t")
                edges.add((caller, callee))
        return Graph({m: sorted(v) for m, v in methods.items()}, names, edges)


def compare(base, head, entries):
    changed = {m for m in base.methods.keys() | head.methods.keys()
               if base.methods.get(m) != head.methods.get(m)}
    changed.update(caller for caller, _ in base.edges ^ head.edges)
    report = {"changedMethods": sorted(changed), "paths": [], "missingEntries": [],
              "unmappedChanges": [], "snapshots": {}}
    mapped = set()
    for version, graph in (("base", base), ("head", head)):
        seeds = changed.intersection(graph.methods)
        callers = graph.paths(seeds, reverse=True)
        report["snapshots"][version] = dict(graph.summary(), callers=sorted(callers),
                                            callees=sorted(graph.paths(seeds)))
        for key, entry in sorted(entries.items()):
            matches = {m for m, name in graph.names.items() if entry in (m, name)}
            if not matches:
                report["missingEntries"].append({"version": version, "id": key})
            reachable = graph.paths(matches)
            mapped.update(seeds.intersection(reachable))
            for method in sorted(seeds.intersection(reachable)):
                path = [method]
                while reachable[path[-1]] is not None:
                    path.append(reachable[path[-1]])
                report["paths"].append({"version": version, "id": key, "path": path[::-1]})
    report["unmappedChanges"] = sorted(changed - mapped)
    return report
