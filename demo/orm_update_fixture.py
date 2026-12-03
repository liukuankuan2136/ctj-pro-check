"""用 MyBatis 实际执行固定提交中的 Mapper，并以独立连接读回验收。"""

from datetime import datetime, timezone
import json
from pathlib import Path

from init import commit, git, write
from java_evidence_probe import JavaEvidenceProbe, demo_h2
from verify import DEV, JAR, REPO, require

RULES = ("SS-05-04-07", "SS-05-04-08")
MODULE = "ledger-mybatis"
SUBJECT = MODULE + "/src/main/resources/ContactMapper.xml"
PROBE = MODULE + "/src/test/java/example/OrmUpdateProbe.java"
GOOD = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE mapper PUBLIC "-//mybatis.org//DTD Mapper 3.0//EN" "https://mybatis.org/dtd/mybatis-3-mapper.dtd">
<mapper namespace="example.ContactMapper">
  <update id="patchPhone">
    UPDATE contacts SET phone = #{phone,jdbcType=VARCHAR}, update_time = #{now} WHERE id = #{id}
  </update>
</mapper>
"""
BAD = GOOD.replace("update_time = #{now}", "name = #{staleName}")


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, SUBJECT, GOOD)
    write(repo, PROBE, (Path(__file__).parent / "fixtures/OrmUpdateProbe.java").read_text(encoding="utf-8"))
    base = commit(repo, "baseline partial ORM write with audit timestamp", 13)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, BAD)
    return base, commit(repo, "regress audit timestamp and overwrite a stale field", 14)


def observe(repo, revision, probe, target):
    libraries = list((JAR.parent / "demo-libs").glob("mybatis-*.jar"))
    require(len(libraries) == 1, "请先用 cloud/pom.xml 构建 Pro Check 的 MyBatis 验收依赖")
    with demo_h2() as jar:
        database, orm, clock, *rows = probe.observe(repo, revision, (PROBE,), "example.OrmUpdateProbe",
                                                    libraries=(jar, *libraries), resources=(SUBJECT,))
    artifact = "ci://orm-update/" + revision
    require(len(rows) == 3 and orm != "null", (orm, rows))
    samples = []

    def sql_null(value):
        return None if value == "<null>" else value

    for row in rows:
        scenario, count, phone, concurrent, columns, old_phone, old_name, old_time, new_phone, new_name, new_time, sql = row.split("|")
        samples.append({"caseKind": scenario, "traceRef": artifact + "/" + scenario, "observedSql": sql,
                        "affectedRows": int(count), "committed": True, "readOutsideWriteTransaction": True,
                        "rowImageComplete": True, "observedSetColumns": columns.split(","),
                        "before": {"phone": sql_null(old_phone), "name": old_name, "update_time": old_time},
                        "after": {"phone": sql_null(new_phone), "name": new_name, "update_time": new_time},
                        "requestedValues": {"phone": sql_null(phone)},
                        "concurrentValues": {} if concurrent == "<null>" else {"name": concurrent},
                        "businessValueChanged": sql_null(old_phone) != sql_null(new_phone),
                        "clockWindowStart": clock, "clockWindowEnd": clock, "timestampBefore": old_time,
                        "timestampAfter": new_time})
    return {"testCase": target, "jobId": "orm-fixture-" + revision[:12], "artifact": artifact, "ormVersion": orm,
            "databaseVersion": "H2 " + database, "updateEntry": "example.ContactMapper.patchPhone",
            "scenario": "patch existing contact", "inputBoundary": "replacement, null, interleaved independent update",
            "assertion": "verify prepared SET columns and independently read the committed row",
            "fixtureRef": "git:" + revision + ":" + PROBE, "updateTraceComplete": True,
            "clockContractRef": "contract://contact/fixed-application-clock", "timestampColumn": "update_time",
            "timestampSource": "APPLICATION", "fieldOwnershipRef": "contract://contact/patch-phone",
            "systemManagedColumns": ["update_time"], "samples": samples}


def verify_updates(app, binding, preview, record_batch, examples=None):
    environment, target = "controlled-mybatis-h2-ci", "patch-contact-phone"
    previous = app.snapshot()
    bindings = [dict(binding(rule, module=MODULE), parameters={"evidenceSubject": SUBJECT,
                     "evidenceEnvironment": environment, "evidenceTarget": target}) for rule in RULES]
    trial = preview(app, previous, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(previous, bindings)
    probe = JavaEvidenceProbe()
    original = observe(app.repo, app.base, probe, target)
    introduced = observe(app.repo, app.head, probe, target)

    def submit(rule, material, revision=None, expected=201, token=None, **overrides):
        data = {"ruleId": rule, "ruleVersion": "1.7.0", "headSha": revision or app.head, "moduleKey": MODULE,
                "subjectPath": SUBJECT, "environment": environment, "sourceRef": material["artifact"],
                "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material, **overrides}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **options)

    def statuses(run):
        return {review["ruleId"]: review["status"] for review in run["evidenceReviews"]}

    reports = []
    unreported = app.runtime(app.scan())
    require(statuses(unreported) == dict.fromkeys(RULES, "NOT_COVERED"), unreported["coverage"])
    for rule in RULES:
        submit(rule, introduced, expected=400, ruleVersion="1.6.0")
        submit(rule, introduced, expected=403, token=DEV)
        reports.append(submit(rule, original, app.base))
        require(reports[-1]["status"] == "PASS", reports[-1])
        reports.append(submit(rule, dict(introduced, updateTraceComplete=False)))
        require(reports[-1]["status"] == "NOT_COVERED", reports[-1])
        alternate = dict(original, samples=original["samples"][:1])
        reports.append(submit(rule, alternate, environment="other-environment"))
        require(reports[-1]["status"] == ("PASS" if rule == RULES[0] else "NOT_COVERED"), reports[-1])
        if rule == RULES[0]:
            no_readback = [{key: value for key, value in sample.items() if key != "timestampAfter"}
                           for sample in introduced["samples"]]
            reports.append(submit(rule, dict(introduced, samples=no_readback)))
            require(reports[-1]["status"] == "NOT_COVERED", reports[-1])
    incomplete = app.runtime(app.scan())
    require(statuses(incomplete) == dict.fromkeys(RULES, "NOT_COVERED") and not incomplete["newHits"], incomplete)
    reports.extend(submit(rule, introduced) for rule in RULES)
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 2
            and statuses(first) == dict.fromkeys(RULES, "HIT"), first)
    ids = {hit["findingId"] for hit in first["newHits"]}
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and {hit["findingId"] for hit in repeat["newHits"]} == ids, repeat)
    write(app.repo, SUBJECT, GOOD + "<!-- Restore partial update and advance the audit timestamp. -->\n")
    fixed = commit(app.repo, "restore field ownership and audit time", 15)
    uncovered = app.runtime(app.scan())
    require(statuses(uncovered) == dict.fromkeys(RULES, "NOT_COVERED") and all(
            app.call("/findings/" + id_)["status"] != "RESOLVED" for id_ in ids), uncovered)
    corrected = observe(app.repo, fixed, probe, target)
    reports.extend(submit(rule, corrected, fixed) for rule in RULES)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and statuses(repaired) == dict.fromkeys(RULES, "PASS")
            and not repaired["newHits"], repaired)
    closed = [app.call("/findings/" + id_) for id_ in sorted(ids)]
    require(all(finding["status"] == "RESOLVED" and finding["resolvedRunId"] == repaired["runId"] for finding in closed), closed)
    record_batch(examples, "rule-executors-53-orm-updates.json", trial, first, repeat, repaired, closed,
                 reports=reports, missingRecheck={key: uncovered[key] for key in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"ormUpdateRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedFindings": sorted(ids)}))
