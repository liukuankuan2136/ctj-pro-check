"""Verify the specification index, the delivery ledger and recorded acceptance runs."""
from collections import Counter
from pathlib import Path
import json
import re

from songshan_catalog import AUTOMATION, EVIDENCE_PROFILES


ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT.parent / "docs"
LEDGER = DOCS / "06-验收与进度/规则执行进度.md"
SPEC = DOCS / "03-开发手册/规则执行器开发手册"
SAMPLES = ROOT / "demo" / "api-examples"
RULE_ROW = re.compile(r"^\| `(\S+?)`<br>[^|]+\|[^|]+\|\s*([^|]+?)\s*\|", re.M)
LEDGER_ROW = re.compile(r"^\| `(\S+?)` \|[^|\n]+\|[^|\n]+\| ([^|\n]+?) \|$", re.M)


def verify():
    text = LEDGER.read_text(encoding="utf-8")
    ledger_rows = LEDGER_ROW.findall(text.split("\n## 逐条状态\n", 1)[1])
    ledger = dict(ledger_rows)
    assert len(ledger_rows) == len(ledger), "Duplicate delivery ledger rows"
    spec_rows = [row for path in SPEC.glob("*.md") if path.name != "待裁定规则.md"
                 for row in RULE_ROW.findall(path.read_text(encoding="utf-8"))]
    assert len(spec_rows) == len(dict(spec_rows)) == len(ledger) == 322
    assert set(ledger) == set(dict(spec_rows)), "Ledger and chapter specifications have different rule IDs"
    withheld = set(re.findall(r"^\| \[(SS-[0-9-]+(?:\.[0-9]+)?)", (SPEC / "待裁定规则.md").read_text(encoding="utf-8"), re.M))
    assert {rule for rule, mode in spec_rows if mode == "待裁定"} == withheld
    assert {rule for rule, status in ledger_rows if status == "待裁定"} == withheld and len(withheld) >= 18
    assert {"SS-01-01-09"} <= withheld and not withheld.intersection(set(AUTOMATION) | set(EVIDENCE_PROFILES))

    checked_batches = set()
    for sample in sorted(SAMPLES.glob("rule-executors-*.json")):
        batch = int(sample.name.split("-")[2])
        response = json.loads(sample.read_text(encoding="utf-8"))
        first, repeat, repaired = (response[key] for key in ("firstRun", "rescan", "recheck"))
        release = response["ruleSnapshot"]
        assert release["snapshotId"] == first["snapshotId"] == repeat["snapshotId"] == repaired["snapshotId"], sample
        assert first["runId"] in text and repaired["runId"] in text and sample.name in text, sample
        assert repeat["createdFindingCount"] == 0 and not repaired["newHits"], sample
        resolved = {row["findingId"] for row in response["findings"]
                    if row["status"] == "RESOLVED" and row["resolvedRunId"] == repaired["runId"]
                    and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                            for event in row["history"])}
        assert resolved and resolved == {hit["findingId"] for hit in first["newHits"]}, sample
        listed_rules = {rule for rule, status in ledger_rows if status == f"批次 {batch}"}
        bound_rules = {binding["ruleId"] for binding in release["bindings"]}
        supporting = {component["ruleId"] for definition in release["definitions"]
                      if definition["ruleId"] in listed_rules for component in definition.get("evidenceComponents", [])}
        supporting.update(relation["ruleId"] for definition in release["definitions"]
                          if definition["ruleId"] in listed_rules for relation in definition.get("relatedRules", [])
                          if relation["relation"] == "PARTIAL")
        assert listed_rules <= bound_rules <= listed_rules | supporting, sample
        checked_batches.add(f"批次 {batch}")
    assert checked_batches == {status for status in ledger.values() if status.startswith("批次 ")}, "Missing batch sample"
    print(dict(Counter(ledger.values())))


if __name__ == "__main__":
    verify()
