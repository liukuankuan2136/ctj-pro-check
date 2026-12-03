"""验证实际 toMap 空值和 subList 父列表修改的 CI 报告。"""

from datetime import datetime, timezone
import json

from init import commit, git, write
from java_evidence_probe import JavaEvidenceProbe
from songshan_fixture import JAVA
from verify import DEV, REPO, require

COLLECTOR, SUBLIST = ("SS-01-06-04", "SS-01-06-08")
RULES = (COLLECTOR, SUBLIST)
SUBJECT = JAVA + "CollectionBehavior.java"
PROBE = "app-web/src/test/java/example/CollectionBehaviorProbe.java"
GOOD = """package example;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

class CollectionBehavior {
    record Entry(String id, String value) {}

    static Map<String, String> indexed(List<Entry> inputs) {
        return inputs.stream().filter(row -> row.value() != null).collect(Collectors.toMap(Entry::id, Entry::value));
    }

    static List<String> slice(List<String> parent) {
        return new ArrayList<>(parent.subList(1, 3));
    }
}
"""
BAD = (GOOD.replace(".filter(row -> row.value() != null)", "")
       .replace("new ArrayList<>(parent.subList(1, 3))", "parent.subList(1, 3)"))
HARNESS = """package example;

import java.util.ArrayList;
import java.util.ConcurrentModificationException;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.stream.Collectors;

class CollectionBehaviorProbe {
    public static void main(String[] args) {
        for (String mode : List.of("FILTER", "USE_DEFAULT", "REJECT_INPUT")) {
            for (String shape : List.of("NON_NULL", "NULL")) {
                collect(mode, shape);
            }
        }
        for (String mode : List.of("DETACHED_COPY", "REBOUND_VIEW")) {
            for (String operation : List.of("ADD", "REMOVE")) {
                changeParent(mode, operation);
            }
        }
    }

    private static void collect(String mode, String shape) {
        var first = new CollectionBehavior.Entry("a", "alpha");
        var second = new CollectionBehavior.Entry("b", shape.equals("NULL") ? null : "beta");
        var inputs = List.of(first, second);
        String prefix = "MAP|" + mode + "|" + shape + "|";
        if (mode.equals("REJECT_INPUT") && inputs.stream().anyMatch(row -> row.value() == null)) {
            System.out.println(prefix + "REJECTED_INPUT|");
            return;
        }
        try {
            Map<String, String> values = mode.equals("FILTER") ? CollectionBehavior.indexed(inputs)
                    : inputs.stream().collect(Collectors.toMap(CollectionBehavior.Entry::id,
                            row -> row.value() == null ? "substitute" : row.value()));
            String formatted = new TreeMap<>(values).entrySet().stream()
                    .map(row -> row.getKey() + "=" + row.getValue()).collect(Collectors.joining(","));
            System.out.println(prefix + "RETURNED|" + formatted);
        } catch (NullPointerException failure) {
            System.out.println(prefix + "NULL_VALUE_FAILURE|");
        }
    }

    private static void changeParent(String mode, String operation) {
        var parent = new ArrayList<>(List.of("before", "one", "two", "after"));
        var view = CollectionBehavior.slice(parent);
        if (operation.equals("ADD")) {
            parent.add(0, "first");
        } else {
            parent.remove(3);
        }
        if (mode.equals("REBOUND_VIEW")) {
            view = parent.subList(1, 3);
        }
        String prefix = "LIST|" + mode + "|" + operation + "|" + String.join(",", parent) + "|";
        try {
            String originalView = String.join(",", view);
            view.set(0, "updated");
            System.out.println(prefix + "ACCESSED|" + originalView + "|" + String.join(",", view) + "|"
                    + String.join(",", parent));
        } catch (ConcurrentModificationException failure) {
            System.out.println(prefix + "CONCURRENT_MODIFICATION|||");
        }
    }
}
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, PROBE, HARNESS)
    write(repo, SUBJECT, GOOD)
    base = commit(repo, "baseline collection pipelines and isolated slices", 43)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, BAD)
    return base, commit(repo, "regress null collection and retain invalidated view", 44)


def verify_behavior(app, binding, preview, record_batch, examples=None):
    module, environment, target = "app-web", "controlled-jdk-collection-behavior", "catalog-pipeline"
    initial = app.snapshot()
    bindings = [dict(binding(rule), parameters={"evidenceSubject": SUBJECT, "evidenceEnvironment": environment,
                                               "evidenceTarget": target}) for rule in RULES]
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(initial, bindings)
    probe = JavaEvidenceProbe()

    def materials(revision):
        rows = probe.observe(app.repo, revision, (SUBJECT, PROBE), "example.CollectionBehaviorProbe")
        artifact = "ci://collection-behavior/" + revision
        common = {"testCase": target, "jobId": "collection-behavior-" + revision[:12], "artifact": artifact,
                  "jdkVersion": probe.version, "scenario": "catalog-pipeline",
                  "inputBoundary": "nullable mapper and mutations outside the sublist",
                  "assertion": "collector and sublist caller contracts", "executed": True}
        policies = {}
        for index, row in enumerate(rows):
            kind, mode, scenario, *observed = row.split("|")
            reference = artifact + "/case/" + str(index + 1)
            if kind == "MAP":
                outcome, entries = observed
                material = policies.setdefault(mode, dict(common, nullPolicy=mode, defaultValue="substitute",
                                                          policyRef="contract://collection/index", samples=[],
                                                          pipelineRef="git:CollectionBehavior/indexed",
                                                          valueMapperRef="git:CollectionBehavior/Entry.value"))
                sample = {"observationRef": reference, "outcome": outcome,
                          "mappedValues": [{"key": "a", "value": "alpha"},
                                           {"key": "b", "value": None if scenario == "NULL" else "beta"}]}
                if outcome == "RETURNED":
                    sample["observedMap"] = dict(item.split("=") for item in entries.split(",") if item)
            else:
                parent_after, outcome, view, view_after, parent_edited = observed
                material = policies.setdefault(mode, dict(common, viewPolicy=mode, sublistPath="git:CollectionBehavior/slice",
                                                          implementation="java.util.ArrayList", samples=[],
                                                          policyRef="contract://collection/rebuild-slice"))
                sample = {"observationRef": reference, "parentBefore": ["before", "one", "two", "after"],
                          "parentChange": scenario, "from": 1, "to": 3, "changeIndex": 0 if scenario == "ADD" else 3,
                          "addedValue": "first", "parentAfterChange": parent_after.split(","), "outcome": outcome}
                if outcome == "ACCESSED":
                    sample.update(observedView=view.split(","), viewAfterEdit=view_after.split(","),
                                  parentAfterEdit=parent_edited.split(","), editedValue="updated")
            material["samples"].append(sample)
        return {COLLECTOR: policies["FILTER"], SUBLIST: policies["DETACHED_COPY"], "policies": policies}

    def submit(rule, material, revision=None, expected=201, token=None, **overrides):
        data = {"ruleId": rule, "ruleVersion": "1.7.0", "headSha": revision or app.head, "moduleKey": module,
                "subjectPath": SUBJECT, "environment": environment, "sourceRef": material["artifact"],
                "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material, **overrides}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **options)

    def statuses(run):
        return {review["ruleId"]: review["status"] for review in run["evidenceReviews"]}

    historical = materials(app.base)
    introduced = materials(app.head)
    for rule in RULES:
        submit(rule, introduced[rule], expected=400, ruleVersion="1.6.0")
        submit(rule, introduced[rule], expected=403, token=DEV)
    without = app.runtime(app.scan())
    require(statuses(without) == dict.fromkeys(RULES, "NOT_COVERED"), without["coverage"])
    gaps = [submit(rule, dict(introduced[rule], samples=[])) for rule in RULES]
    incomplete = app.runtime(app.scan())
    require(statuses(incomplete) == dict.fromkeys(RULES, "NOT_COVERED") and not incomplete["newHits"],
            incomplete["coverage"])
    supplementary = [submit(COLLECTOR, introduced["policies"][policy], environment="policy-" + policy)
                     for policy in ("USE_DEFAULT", "REJECT_INPUT")]
    supplementary.append(submit(SUBLIST, introduced["policies"]["REBOUND_VIEW"], environment="policy-rebound"))
    require(all(report["status"] == "PASS" for report in supplementary), supplementary)
    baseline = [submit(rule, historical[rule], app.base) for rule in RULES]
    failures = [submit(rule, introduced[rule]) for rule in RULES]
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 2
            and statuses(first) == dict.fromkeys(RULES, "HIT"), first["evidenceReviews"])
    ids = {item["findingId"] for item in first["newHits"]}
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and {item["findingId"] for item in repeat["newHits"]} == ids, repeat)
    write(app.repo, SUBJECT, GOOD + "\n// 重新核对收集器和切片的调用范围。\n")
    fixed = commit(app.repo, "restore null filtering and detach slices", 45)
    uncovered = app.runtime(app.scan())
    require(statuses(uncovered) == dict.fromkeys(RULES, "NOT_COVERED")
            and all(app.call("/findings/" + item)["status"] != "RESOLVED" for item in ids), uncovered["coverage"])
    fixed_material = materials(fixed)
    accepted = [submit(rule, fixed_material[rule], fixed) for rule in RULES]
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and statuses(repaired) == dict.fromkeys(RULES, "PASS"), repaired["evidenceReviews"])
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-45-collection-behavior.json", trial, first, repeat, repaired, findings,
                 reports=[*gaps, *supplementary, *baseline, *failures, *accepted],
                 missingRecheck={key: uncovered[key] for key in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"collectionBehaviorRunId": first["runId"], "snapshotId": first["snapshotId"],
                      "baseSha": first["baseSha"], "headSha": first["headSha"], "rescanRunId": repeat["runId"],
                      "fixedRunId": repaired["runId"], "fixedHeadSha": fixed, "resolvedCount": len(findings)}))
