"""用真实 JDBC 写入和独立连接读回验收捕获异常后的事务结果。"""

from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import zipfile

from init import commit, git, write
from java_evidence_probe import JavaEvidenceProbe
from songshan_fixture import JAVA
from verify import DEV, JAR, REPO, require

RULE = "SS-02-02-05"
SUBJECT = JAVA + "OrderTransaction.java"
PROBE = "app-web/src/test/java/example/OrderTransactionProbe.java"
GOOD = """package example;

import java.sql.Connection;
import java.sql.SQLException;

class OrderTransaction {
    record Result(boolean failureCaught, boolean priorWrite, String transactionAction) {}

    static Result save(Connection connection, boolean failFollowUp) throws SQLException {
        connection.setAutoCommit(false);
        boolean written = false;
        try {
            insert(connection, "reservation");
            written = true;
            insert(connection, failFollowUp ? "reservation" : "outbox");
            connection.commit();
            return new Result(false, written, "COMMITTED");
        } catch (SQLException failure) {
            if (!"23505".equals(failure.getSQLState())) {
                throw failure;
            }
            connection.rollback();
            return new Result(true, written, "EXPLICIT_ROLLBACK");
        }
    }

    private static void insert(Connection connection, String id) throws SQLException {
        try (var stmt = connection.prepareStatement("INSERT INTO orders(id) VALUES (?)")) {
            stmt.setString(1, id);
            stmt.executeUpdate();
        }
    }
}
"""
BAD = GOOD.replace('connection.rollback();\n            return new Result(true, written, "EXPLICIT_ROLLBACK");',
                   'connection.commit();\n            return new Result(true, written, "COMMITTED");')
HARNESS = """package example;

import java.sql.DriverManager;
import java.sql.SQLException;
import java.util.ArrayList;

class OrderTransactionProbe {
    private static final String URL = "jdbc:h2:mem:order_fixture;DB_CLOSE_DELAY=-1";

    public static void main(String[] args) throws SQLException {
        try (var connection = DriverManager.getConnection(URL);
             var statement = connection.createStatement()) {
            statement.executeUpdate("CREATE TABLE orders (id VARCHAR(255) PRIMARY KEY)");
            System.out.println(connection.getMetaData().getDatabaseProductVersion());
        }
        for (boolean fail : new boolean[] {false, true}) {
            try (var connection = DriverManager.getConnection(URL);
                 var statement = connection.createStatement()) {
                statement.executeUpdate("DELETE FROM orders");
                statement.executeUpdate("INSERT INTO orders(id) VALUES ('existing')");
            }
            String baseline = readCommittedRows();
            OrderTransaction.Result result;
            try (var connection = DriverManager.getConnection(URL)) {
                result = OrderTransaction.save(connection, fail);
            }
            String finalRows = readCommittedRows();
            System.out.println((fail ? "CAUGHT_FAILURE" : "SUCCESS") + "|" + result.failureCaught() + "|"
                    + result.priorWrite() + "|" + result.transactionAction() + "|" + baseline + "|" + finalRows);
        }
    }

    private static String readCommittedRows() throws SQLException {
        var ids = new ArrayList<String>();
        try (var connection = DriverManager.getConnection(URL);
             var statement = connection.createStatement();
             var rows = statement.executeQuery("SELECT id FROM orders ORDER BY id")) {
            while (rows.next()) {
                ids.add(rows.getString(1));
            }
        }
        return String.join(",", ids);
    }
}
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, PROBE, HARNESS)
    write(repo, SUBJECT, GOOD)
    base = commit(repo, "baseline atomic rollback after caught SQL exception", 53)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, BAD)
    return base, commit(repo, "commit partial transaction after caught failure", 54)


def observe(repo, revision, probe):
    # 只使用 Pro Check 自身构建内的演示数据库，不读取被审项目的 Maven 和依赖。
    with tempfile.TemporaryDirectory(prefix="procheck-h2-test-driver-") as directory:
        root = Path(directory)
        with zipfile.ZipFile(JAR) as artifact:
            names = [name for name in artifact.namelist()
                     if name.startswith("BOOT-INF/lib/h2-") and name.endswith(".jar")]
            require(len(names) == 1, names)
            jar = root / Path(names[0]).name
            jar.write_bytes(artifact.read(names[0]))
        return probe.observe(repo, revision, (SUBJECT, PROBE), "example.OrderTransactionProbe", libraries=(jar,))


def verify_transaction(app, binding, preview, record_batch, examples=None):
    module, environment, target = "app-web", "controlled-h2-transaction-ci", "save-reservation"
    initial = app.snapshot()
    bindings = [dict(binding(RULE), parameters={"evidenceSubject": SUBJECT, "evidenceEnvironment": environment,
                                               "evidenceTarget": target})]
    trial = preview(app, initial, bindings)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 1, trial)
    release = app.publish(initial, bindings)
    probe = JavaEvidenceProbe()

    def materials(revision):
        version, *rows = observe(app.repo, revision, probe)
        require(len(rows) == 2, rows)
        artifact = "ci://transaction-fixture/" + revision
        samples = []
        for row in rows:
            path, caught, prior_write, action, before, after = row.split("|")
            reference = artifact + "/" + path
            samples.append({"path": path, "observationRef": reference, "transactionAction": action,
                            "rowsBefore": before.split(","), "persistedRowsAfter": after.split(","),
                            "finishedExecution": True, "readOutsideTransaction": True,
                            "failureCaught": caught == "true", "priorWriteObserved": prior_write == "true",
                            "caughtFailureRef": reference + "/sqlstate-23505"})
        return {"testCase": target, "jobId": "transaction-fixture-" + revision[:12], "artifact": artifact,
                "scenario": "save-reservation-and-outbox", "inputBoundary": "second write unique constraint",
                "assertion": "independent SQL read-back of transaction result", "transactionEntry": "OrderTransaction.save",
                "databaseVersion": version, "failureFixtureRef": "git:OrderTransactionProbe/duplicate-key",
                "transactionContractRef": "contract://reservation/atomic", "failurePolicy": "ATOMIC_ROLLBACK",
                "successfulWrites": ["reservation", "outbox"], "samples": samples}

    def submit(material, revision=None, expected=201, token=None, **overrides):
        data = {"ruleId": RULE, "ruleVersion": "1.7.0", "headSha": revision or app.head, "moduleKey": module,
                "subjectPath": SUBJECT, "environment": environment, "sourceRef": material["artifact"],
                "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material, **overrides}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=data, **options)

    def status(run):
        return run["evidenceReviews"][0]["status"]

    original = materials(app.base)
    introduced = materials(app.head)
    unreported = app.runtime(app.scan())
    require(status(unreported) == "NOT_COVERED", unreported["coverage"])
    submit(introduced, expected=400, ruleVersion="1.6.0")
    submit(introduced, expected=403, token=DEV)
    missing = submit(dict(introduced, samples=introduced["samples"][:1]))
    incomplete = app.runtime(app.scan())
    require(status(incomplete) == "NOT_COVERED" and not incomplete["newHits"], incomplete["coverage"])
    partial = submit(dict(introduced, failurePolicy="APPROVED_PARTIAL",
                          approvedRetainedWrites=["reservation"], transactionContractRef="contract://reservation/partial"),
                     environment="approved-partial-fixture")
    require(partial["status"] == "PASS", partial)
    baseline = submit(original, app.base)
    failure = submit(introduced)
    first = app.runtime(app.scan())
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 1
            and status(first) == "HIT", first["evidenceReviews"])
    finding = first["newHits"][0]["findingId"]
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and repeat["newHits"][0]["findingId"] == finding, repeat)
    write(app.repo, SUBJECT, GOOD + "\n// 捕获后明确回滚同一事务。\n")
    fixed = commit(app.repo, "restore atomic transaction rollback", 55)
    uncovered = app.runtime(app.scan())
    require(status(uncovered) == "NOT_COVERED" and app.call("/findings/" + finding)["status"] != "RESOLVED",
            uncovered["coverage"])
    accepted = submit(materials(fixed), fixed)
    repaired = app.runtime(app.scan())
    require(repaired["snapshotId"] == first["snapshotId"] and not repaired["newHits"] and status(repaired) == "PASS",
            repaired["evidenceReviews"])
    closed = app.call("/findings/" + finding)
    require(closed["status"] == "RESOLVED" and closed["resolvedRunId"] == repaired["runId"]
            and any(event["action"] == "RECHECK_RESOLVED" and event["runId"] == repaired["runId"]
                    for event in closed["history"]), closed)
    record_batch(examples, "rule-executors-48-transaction-result.json", trial, first, repeat, repaired, [closed],
                 reports=[missing, partial, baseline, failure, accepted],
                 missingRecheck={key: uncovered[key] for key in ("runId", "headSha", "status", "evidenceReviews")})
    print(json.dumps({"transactionRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": 1}))
