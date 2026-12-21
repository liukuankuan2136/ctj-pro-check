"""验收目标 JDK 的 Map 空值与集合遍历证据。"""

from datetime import datetime, timezone
import json

from init import commit, git, write
from java_evidence_probe import JavaEvidenceProbe
from songshan_fixture import JAVA
from verify import DEV, REPO, require

NULLS, ORDER = ("SS-01-06-19", "SS-01-06-20")
RULES = (NULLS, ORDER)
SUBJECT = JAVA + "CollectionContract.java"
PROBE = "app-web/src/test/java/example/CollectionProbe.java"
GOOD = """package example;

import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

class CollectionContract {
    static Map<String, String> index() {
        return new ConcurrentHashMap<>();
    }

    static boolean store(Map<String, String> target, String key, String value) {
        if (key == null || value == null) {
            return false;
        }
        target.put(key, value);
        return true;
    }

    static List<String> ordered(List<String> inputs) {
        Map<String, String> byId = new LinkedHashMap<>();
        inputs.forEach(id -> byId.put(id, id));
        return List.copyOf(byId.keySet());
    }

    static List<String> ranked(List<String> inputs) {
        return inputs.stream().sorted(Comparator.comparingInt(CollectionContract::rank)).toList();
    }

    static int rank(String id) {
        return id.equals("b") ? 2 : 1;
    }
}
"""
BAD = (GOOD.replace("import java.util.LinkedHashMap;", "import java.util.HashMap;")
       .replace("new LinkedHashMap<>()", "new HashMap<>()")
       .replace("        if (key == null || value == null) {\n            return false;\n        }\n", ""))
HARNESS = """package example;

import java.util.Comparator;
import java.util.HashMap;
import java.util.Hashtable;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

class CollectionProbe {
    public static void main(String[] args) {
        for (var order : List.of(List.of("a", "b", "c"), List.of("c", "a", "b"))) {
            for (int run = 0; run < 2; run++) {
                System.out.println("INSERTION|" + run + "|" + String.join(",", order) + "|"
                        + String.join(",", CollectionContract.ordered(order)));
                System.out.println("RANKED|" + run + "|" + String.join(",", order) + "|"
                        + String.join(",", CollectionContract.ranked(order)));
            }
        }
        for (String axis : List.of("KEY", "VALUE")) {
            String key = axis.equals("KEY") ? null : "id";
            String value = axis.equals("VALUE") ? null : "description";
            var target = CollectionContract.index();
            String application;
            try {
                application = CollectionContract.store(target, key, value) ? "STORED" : "FILTERED";
            } catch (NullPointerException ex) {
                application = "UNHANDLED_EXCEPTION";
            }
            printMap("target", axis, CollectionContract.index(), key, value, application);
            printMap("hash", axis, new HashMap<>(), key, value, "REFERENCE");
            printMap("table", axis, new Hashtable<>(), key, value, "REFERENCE");
            printMap("tree", axis, new TreeMap<>(), key, value, "REFERENCE");
            printMap("tree-custom", axis, new TreeMap<>(Comparator.nullsFirst(Comparator.naturalOrder())),
                    key, value, "REFERENCE");
        }
    }

    private static void printMap(String name, String axis, Map<String, String> target, String key, String value,
                                 String application) {
        if (application.equals("REFERENCE")) {
            try {
                target.put(key, value);
                application = "STORED";
            } catch (NullPointerException failure) {
                application = "REJECTED";
            }
            target.clear();
        }
        String directPut;
        try {
            target.put(key, value);
            directPut = target.containsKey(key) ? "STORED" : "MISSING";
        } catch (NullPointerException failure) {
            directPut = "THREW";
        }
        System.out.println("MAP|" + name + "|" + target.getClass().getName() + "|" + axis + "|"
                + directPut + "|" + application);
    }
}
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, PROBE, HARNESS)
    write(repo, SUBJECT, GOOD)
    base = commit(repo, "baseline Java collections contracts", 34)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, BAD)
    return base, commit(repo, "regress map null validation and traverse unordered map", 35)


def verify_collections(app, binding, preview, record_batch, examples=None):
    module, environment, target = "app-web", "controlled-collections-ci", "catalog-write-and-traverse"
    initial = app.snapshot()
    bindings = [dict(binding(rule), parameters={"evidenceSubject": SUBJECT, "evidenceEnvironment": environment,
                                               "evidenceTarget": target}) for rule in RULES]
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(initial, bindings)
    probe = JavaEvidenceProbe()

    def materials(revision):
        stdout = probe.observe(app.repo, revision, (SUBJECT, PROBE), "example.CollectionProbe")
        artifact = "ci://collections-fixture/" + revision
        common = {"testCase": target, "jobId": "collections-" + revision[:12], "artifact": artifact,
                  "jdkVersion": probe.version, "scenario": "catalog-index", "inputBoundary": "null entries and permutations",
                  "assertion": "declared write and traversal contracts", "executed": True}
        orders = {}
        maps = {}
        for index, line in enumerate(stdout):
            kind, *fields = line.split("|")
            reference = artifact + "/queries/" + str(index + 1)
            if kind == "MAP":
                name, implementation, axis, direct, outcome = fields
                report = maps.setdefault(name, dict(common, implementation=implementation, writePath="store",
                                                    policyRef="contract://catalog/map-write",
                                                    nullKeyOutcome="FILTERED", nullValueOutcome="FILTERED", samples=[]))
                report["samples"].append({
                    "axis": axis, "key": None if axis == "KEY" else "id",
                    "value": None if axis == "VALUE" else "description", "directPut": direct,
                    "applicationOutcome": outcome, "observationRef": reference,
                })
            else:
                _, inputs, output = fields
                orders.setdefault(kind, []).append({"inputIds": inputs.split(","), "observedIds": output.split(","),
                                                    "observationRef": reference})
        for name, report in maps.items():
            if name != "target":
                for sample in report["samples"]:
                    field = "nullKeyOutcome" if sample["axis"] == "KEY" else "nullValueOutcome"
                    report[field] = sample["applicationOutcome"]
        maps["tree"]["comparator"] = "NATURAL"
        maps["tree-custom"].update(comparator="CUSTOM", comparatorRef="git:CollectionProbe/nullsFirst")
        ordering = dict(common, orderPolicy="INSERTION", implementation="application.catalog.index",
                        iterationPath="CollectionContract.ordered", policyRef="contract://catalog/insertion-order",
                        samples=orders["INSERTION"])
        sorted_order = dict(ordering, orderPolicy="STABLE_SORT", iterationPath="CollectionContract.ranked",
                            policyRef="contract://catalog/stable-sort", comparatorRef="git:CollectionContract/rank",
                            sortRanks={"a": 1, "b": 2, "c": 1}, samples=orders["RANKED"])
        return {NULLS: maps["target"], ORDER: ordering, "examples": maps, "ranked": sorted_order}

    def submit(rule, material, revision=None, expected=201, token=None, **overrides):
        data = {"ruleId": rule, "ruleVersion": "1.7.0", "headSha": revision or app.head, "moduleKey": module,
                "subjectPath": SUBJECT, "environment": environment, "sourceRef": material["artifact"],
                "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material, **overrides}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **options)

    def statuses(run):
        return {review["ruleId"]: review["status"] for review in run["evidenceReviews"]}

    original = materials(app.base)
    introduced = materials(app.head)
    for rule in RULES:
        submit(rule, introduced[rule], expected=400, ruleVersion="1.6.0")
        submit(rule, introduced[rule], expected=403, token=DEV)
    missing = app.runtime(app.scan())
    require(statuses(missing) == dict.fromkeys(RULES, "NOT_COVERED"), missing["coverage"])
    reports = [submit(rule, dict(introduced[rule], samples=[])) for rule in RULES]
    partial = app.runtime(app.scan())
    require(statuses(partial) == dict.fromkeys(RULES, "NOT_COVERED") and not partial["newHits"], partial["evidenceReviews"])
    supplementary = [
        submit(NULLS, report, app.base, environment="matrix-" + name)
        for name, report in original["examples"].items() if name != "target"
    ]
    supplementary.extend([
        submit(ORDER, original["ranked"], app.base, environment="ranked-example"),
        submit(ORDER, dict(original["ranked"], orderPolicy="SORTED"), app.base, environment="sorted-example"),
        submit(ORDER, dict(original[ORDER], orderPolicy="REPEATABLE"), app.base, environment="repeatable-example"),
    ])
    require(all(report["status"] == "PASS" for report in supplementary), supplementary)
    baseline = [submit(rule, original[rule], app.base) for rule in RULES]
    regressions = [submit(rule, introduced[rule]) for rule in RULES]
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 2
            and statuses(first) == dict.fromkeys(RULES, "HIT"), first["evidenceReviews"])
    ids = {item["findingId"] for item in first["newHits"]}
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and {item["findingId"] for item in repeat["newHits"]} == ids, repeat)
    write(app.repo, SUBJECT, GOOD + "\n// 按调用方契约验证空值和遍历顺序。\n")
    fixed = commit(app.repo, "restore collection write and traversal contracts", 36)
    restricted = app.runtime(app.scan())
    require(statuses(restricted) == dict.fromkeys(RULES, "NOT_COVERED")
            and all(app.call("/findings/" + item)["status"] != "RESOLVED" for item in ids), restricted["coverage"])
    rechecked = materials(fixed)
    accepted = [submit(rule, rechecked[rule], fixed) for rule in RULES]
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and statuses(repaired) == dict.fromkeys(RULES, "PASS"), repaired["evidenceReviews"])
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-42-collection-evidence.json", trial, first, repeat, repaired, findings,
                 reports=[*reports, *supplementary, *baseline, *regressions, *accepted],
                 missingRecheck={key: restricted[key] for key in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"collectionRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": len(findings)}))
