"""执行合成 Java 仓库的固定时钟测试，并验收云端的证据核对。"""

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import tempfile

from init import commit, git, write
from songshan_fixture import JAVA
from verify import DEV, REPO, java_executable, require

YEAR, LEAP = ("SS-01-05-05", "SS-01-05-06")
RULES = (YEAR, LEAP)
SUBJECT = JAVA + "RenewalCalendar.java"
PROBE_PATH = "app-web/src/test/java/example/CalendarProbe.java"
DATES = ("2023-01-26", "2024-01-26", "1900-01-26", "2000-01-26", "2024-02-29")
GOOD = """package example;

import java.time.Clock;
import java.time.LocalDate;
import java.time.Month;

class RenewalCalendar {
    static int yearDays(Clock clock) {
        return LocalDate.now(clock).lengthOfYear();
    }

    static LocalDate anniversary(Clock clock) {
        return LocalDate.now(clock).plusYears(1);
    }

    static LocalDate renewLeapDay(Clock clock) {
        LocalDate candidate = anniversary(clock);
        if (LocalDate.now(clock).getDayOfMonth() == 29 && candidate.getMonth() == Month.FEBRUARY
                && !candidate.isLeapYear()) {
            return candidate.plusDays(1);
        }
        return candidate;
    }
}
"""
BAD = (GOOD.replace("LocalDate.now(clock).lengthOfYear()", "365")
       .replace("LocalDate.now(clock).plusYears(1)", "LocalDate.now(clock).plusDays(365)")
       .replace("LocalDate candidate = anniversary(clock);\n"
                "        if (LocalDate.now(clock).getDayOfMonth() == 29 && candidate.getMonth() == Month.FEBRUARY\n"
                "                && !candidate.isLeapYear()) {\n"
                "            return candidate.plusDays(1);\n"
                "        }\n"
                "        return candidate;", "return LocalDate.now(clock).plusYears(1);"))
PROBE = """package example;

import java.time.Clock;
import java.time.LocalDate;
import java.time.ZoneOffset;

class CalendarProbe {
    public static void main(String[] inputs) {
        for (String input : inputs) {
            var date = LocalDate.parse(input);
            var clock = Clock.fixed(date.atStartOfDay().toInstant(ZoneOffset.UTC), ZoneOffset.UTC);
            System.out.println(date + "|" + RenewalCalendar.yearDays(clock) + "|"
                    + RenewalCalendar.anniversary(clock) + "|" + RenewalCalendar.renewLeapDay(clock));
        }
    }
}
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, PROBE_PATH, PROBE)
    write(repo, SUBJECT, GOOD)
    base = commit(repo, "baseline fixed-clock calendar behavior", 31)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, BAD)
    return base, commit(repo, "regress calendar year and leap anniversary behavior", 32)


def fixed_clock_observations(repo, revision, java):
    # 这里只编译 demo 自建的两个固定 Git 对象。Pro Check 服务只接收报告。
    with tempfile.TemporaryDirectory(prefix="procheck-calendar-ci-") as directory:
        path = Path(directory)
        for subject in (SUBJECT, PROBE_PATH):
            write(path, Path(subject).name, git(repo, "show", f"{revision}:{subject}"))
        javac = java.with_name("javac" + java.suffix)
        subprocess.run([str(javac), "--release", "17", "-encoding", "UTF-8", "-proc:none",
                        "-d", str(path), str(path / "RenewalCalendar.java"), str(path / "CalendarProbe.java")],
                       check=True, capture_output=True)
        result = subprocess.run([str(java), "-cp", str(path), "example.CalendarProbe", *DATES], check=True,
                                capture_output=True, text=True, encoding="utf-8")
    output = [tuple(line.split("|")) for line in result.stdout.splitlines()]
    require([line[0] for line in output] == list(DATES), output)
    return output


def verify_calendar(app, binding, preview, record_batch, examples=None):
    module, environment, target = "app-web", "controlled-calendar-ci", "utc-renewal"
    initial = app.snapshot()
    bindings = [dict(binding(rule), parameters={"evidenceSubject": SUBJECT, "evidenceEnvironment": environment,
                                               "evidenceTarget": target}) for rule in RULES]
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 2, trial)
    release = app.publish(initial, bindings)
    java = java_executable()
    jdk = subprocess.run([str(java), "-version"], check=True, capture_output=True, text=True, encoding="utf-8")
    version = (jdk.stderr or jdk.stdout).splitlines()[0]

    def materials(revision):
        rows = fixed_clock_observations(app.repo, revision, java)
        artifact = "ci://calendar-fixture/" + revision + "/fixed-clock"
        common = {"testCase": target, "jobId": "calendar-fixture-" + revision[:12], "artifact": artifact,
                  "jdkVersion": version, "scenario": "renewal", "inputBoundary": "Gregorian dates in UTC",
                  "assertion": "calendar year length and declared leap-day policy", "executed": True,
                  "fixedClock": True}

        def sample(date, **result):
            return {"caseKey": date, "inputDate": date, "observationRef": artifact + "/" + date, **result}

        return {
            YEAR: dict(common, operation="ANNIVERSARY", samples=[
                sample(date, yearDelta=1, observedDate=anniversary) for date, _, anniversary, _ in rows
            ]),
            LEAP: dict(common, policyRef="contract://renewal/leap-day-to-march-1", leapDayPolicy="MARCH_START",
                       samples=[sample(rows[-1][0], yearDelta=1, observedDate=rows[-1][3])]),
            "days": dict(common, operation="YEAR_LENGTH", samples=[
                sample(date, observedDays=int(days)) for date, days, _, _ in rows
            ]),
        }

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
    without = app.runtime(app.scan())
    require(statuses(without) == dict.fromkeys(RULES, "NOT_COVERED"), without["coverage"])
    for rule in RULES:
        submit(rule, introduced[rule], expected=400, ruleVersion="1.6.0")
        submit(rule, introduced[rule], expected=403, token=DEV)
    gaps = [
        submit(YEAR, dict(original[YEAR], samples=original[YEAR]["samples"][:1])),
        submit(LEAP, {key: value for key, value in introduced[LEAP].items() if key != "policyRef"}),
    ]
    partial = app.runtime(app.scan())
    require(statuses(partial) == dict.fromkeys(RULES, "NOT_COVERED") and not partial["newHits"], partial["evidenceReviews"])
    secondary = [
        submit(YEAR, original["days"], app.base, environment="length-only-ci"),
        submit(YEAR, introduced["days"], environment="length-only-ci"),
        submit(LEAP, dict(introduced[LEAP], leapDayPolicy="FEBRUARY_END"), environment="month-end-contract"),
        submit(LEAP, dict(introduced[LEAP], leapDayPolicy="SPECIFIED_DATE", samples=[
            dict(introduced[LEAP]["samples"][0], contractDate="2025-02-28")
        ]), environment="approved-specified-date"),
    ]
    require([report["status"] for report in secondary] == ["PASS", "HIT", "PASS", "PASS"], secondary)
    baseline = [submit(rule, original[rule], app.base) for rule in RULES]
    regressions = [submit(rule, introduced[rule]) for rule in RULES]
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 2
            and statuses(first) == dict.fromkeys(RULES, "HIT"), first["evidenceReviews"])
    ids = {item["findingId"] for item in first["newHits"]}
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and {item["findingId"] for item in repeat["newHits"]} == ids, repeat)
    write(app.repo, SUBJECT, GOOD + "\n// 恢复受控时钟下的续期行为。\n")
    fixed = commit(app.repo, "restore Gregorian and declared leap-date behavior", 33)
    uncovered = app.runtime(app.scan())
    require(statuses(uncovered) == dict.fromkeys(RULES, "NOT_COVERED")
            and all(app.call("/findings/" + item)["status"] != "RESOLVED" for item in ids), uncovered["coverage"])
    rechecked = materials(fixed)
    accepted = [submit(rule, rechecked[rule], fixed) for rule in RULES]
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"]
            and statuses(repaired) == dict.fromkeys(RULES, "PASS"), repaired["evidenceReviews"])
    findings = [app.call("/findings/" + item) for item in sorted(ids)]
    require(all(item["status"] == "RESOLVED" and item["resolvedRunId"] == repaired["runId"]
                and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                        for event in item["history"]) for item in findings), findings)
    record_batch(examples, "rule-executors-41-calendar-evidence.json", trial, first, repeat, repaired, findings,
                 reports=[*gaps, *secondary, *baseline, *regressions, *accepted],
                 missingRecheck={key: uncovered[key] for key in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"calendarRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": len(findings)}))
