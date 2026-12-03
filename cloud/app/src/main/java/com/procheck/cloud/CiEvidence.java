package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.objects;

/** 对照已留存的 CI 执行结果和数据库状态记录。 */
final class CiEvidence {
    private static final Pattern SHA256 = Pattern.compile("[0-9a-f]{64}");

    private CiEvidence() {}

    static Verdict nonInteractive(Map<String, Object> material) {
        text(material, "jobId");
        text(material, "artifact");
        text(material, "frameworkVersion");
        var executions = objects(material.get("executions"));
        if (executions.isEmpty()) {
            return uncovered("缺少该用例的非交互执行和自动断言记录");
        }
        var failures = new ArrayList<String>();
        var seen = new HashSet<String>();
        boolean incomplete = false;
        for (var execution : executions) {
            String trace = text(execution, "traceRef");
            if (!seen.add(trace)) {
                throw Problem.bad("重复引用同一次测试执行");
            }
            String outcome = text(execution, "outcome");
            switch (outcome) {
                case "NOT_EXECUTED", "INFRASTRUCTURE_FAILURE" -> incomplete = true;
                case "EXECUTED" -> {
                    if (!flag(execution, "interactionTraceComplete") || !flag(execution, "assertionTraceComplete")) {
                        incomplete = true;
                        continue;
                    }
                    if (flag(execution, "requiresInteractiveInput") || flag(execution, "requiresManualOutputCheck")) {
                        failures.add(trace + " 仍依赖人工输入或结果核对");
                    } else if (count(execution, "automaticAssertions") == 0
                            && count(execution, "frameworkExceptionAssertions") == 0) {
                        failures.add(trace + " 已执行但没有自动断言");
                    }
                }
                default -> throw Problem.bad("未知的单元测试执行结果");
            }
        }
        if (!failures.isEmpty()) {
            return new Verdict("HIT", String.join("；", failures));
        }
        return incomplete ? uncovered("测试未执行成功或无法确认交互和断言轨迹")
                : new Verdict("PASS", "CI 执行无需人工输入或核对，且观察到自动断言");
    }

    private static int count(Map<String, Object> row, String name) {
        Object value = row.get(name);
        if (value instanceof Integer number && number >= 0) {
            return number;
        }
        throw Problem.bad("证据字段必须为非负整数 " + name);
    }

    static Verdict coreIncrement(Map<String, Object> material) {
        text(material, "coreRegistryRef");
        text(material, "changeMapRef");
        text(material, "executionManifestRef");
        var changes = objects(material.get("coreChanges"));
        if (!flag(material, "coverageMappingComplete") || changes.isEmpty()) {
            return uncovered("需要已登记核心范围与本次变更到测试用例的完整映射");
        }
        var required = new HashSet<String>();
        var mappedChanges = new HashSet<String>();
        boolean incomplete = false;
        for (var change : changes) {
            if (!mappedChanges.add(text(change, "changeKey"))) {
                throw Problem.bad("增量测试映射含重复的变更标识");
            }
            text(change, "mappingRef");
            var mapped = objects(change.get("requiredCases"));
            incomplete |= mapped.isEmpty();
            mapped.forEach(test -> required.add(text(test, "caseKey")));
        }
        var executions = new HashMap<String, List<String>>();
        for (var execution : objects(material.get("executions"))) {
            String key = text(execution, "caseKey");
            var record = List.of(outcome(execution), text(execution, "jobId"), text(execution, "artifact"));
            var existing = executions.putIfAbsent(key, record);
            if (existing != null && !existing.equals(record)) {
                throw Problem.bad("增量测试报告应选定同一用例的一次实际执行");
            }
        }
        var failed = new ArrayList<String>();
        for (String key : required.stream().sorted().toList()) {
            var execution = executions.get(key);
            if (execution == null || execution.get(0).equals("INFRASTRUCTURE_FAILURE")) {
                incomplete = true;
            } else if (execution.get(0).equals("ASSERTION_FAILURE")) {
                failed.add(key + "（" + execution.get(2) + "）");
            }
        }
        if (!failed.isEmpty()) {
            return new Verdict("HIT", "核心增量对应的单元测试断言失败：" + String.join("、", failed.stream().limit(5).toList()));
        }
        return incomplete ? uncovered("核心变更缺少测试映射或同一提交的有效执行记录")
                : new Verdict("PASS", "所有已登记核心变更对应的单元测试均实际通过");
    }

    static Verdict repeatability(Map<String, Object> material) {
        String isolation = text(material, "isolationManifestRef");
        var runs = objects(material.get("executions"));
        if (runs.size() < 2) {
            return uncovered("需要至少两次独立运行");
        }
        var jobs = new HashSet<String>();
        var inputs = new HashSet<String>();
        var results = new HashSet<List<String>>();
        boolean isolated = true;
        boolean infrastructureFailed = false;
        for (var run : runs) {
            String job = text(run, "jobId");
            if (!jobs.add(job)) {
                throw Problem.bad("可重复性报告重复引用同一个 CI 任务");
            }
            text(run, "artifact");
            inputs.add(digest(run, "controlledInputSha256"));
            isolated &= flag(run, "isolated");
            String outcome = outcome(run);
            infrastructureFailed |= outcome.equals("INFRASTRUCTURE_FAILURE");
            results.add(List.of(outcome, digest(run, "assertionResultSha256")));
        }
        if (!isolated || inputs.size() != 1 || infrastructureFailed) {
            return uncovered("执行样本的受控输入、外部环境隔离或基础设施状态不可比较");
        }
        if (results.size() != 1) {
            return new Verdict("HIT", "等价隔离条件下，测试结果或断言摘要不一致：" + isolation);
        }
        return results.iterator().next().get(0).equals("PASSED")
                ? new Verdict("PASS", "等价隔离条件下多次执行通过，断言摘要一致")
                : uncovered("重复样本均失败，尚缺可复现的成功执行");
    }

    static Verdict databasePreparation(Map<String, Object> material) {
        var clean = Values.object(material.get("cleanExecution"));
        text(clean, "jobId");
        text(clean, "artifact");
        String cleanInput = digest(clean, "controlledInputSha256");
        String cleanOutcome = outcome(clean);
        if (!flag(clean, "isolated") || !flag(clean, "initialTargetRowsVerified")
                || Values.number(clean, "initialTargetRows") != 0) {
            return uncovered("需要独立数据库及测试启动前目标数据为空的可核实记录");
        }
        String preparation = text(clean, "fixturePreparation");
        switch (preparation) {
            case "PROGRAM", "IMPORT" -> text(clean, "fixtureRef");
            case "NO_ROWS_NEEDED" -> text(clean, "noRowsReason");
            default -> throw Problem.bad("无法识别数据库测试数据准备方式");
        }
        if (cleanOutcome.equals("PASSED")) {
            return new Verdict("PASS", preparation.equals("NO_ROWS_NEEDED")
                    ? "测试在没有预存目标记录的隔离库中直接通过"
                    : "测试在没有预存目标记录的隔离库中自行准备数据并通过");
        }
        if (!cleanOutcome.equals("ASSERTION_FAILURE") || !clean.containsKey("missingFixtureRef")
                || material.get("prepopulatedExecution") == null) {
            return uncovered("缺少能把失败归因于预存数据的空库和对照执行记录");
        }
        text(clean, "missingFixtureRef");
        var existing = Values.object(material.get("prepopulatedExecution"));
        text(existing, "jobId");
        text(existing, "artifact");
        if (clean.get("jobId").equals(existing.get("jobId"))
                || !flag(existing, "isolated") || !flag(existing, "initialTargetRowsVerified")
                || !digest(existing, "controlledInputSha256").equals(cleanInput)
                || !outcome(existing).equals("PASSED") || Values.number(existing, "initialTargetRows") <= 0) {
            return uncovered("对照未证明同一测试依赖额外预存的目标记录");
        }
        return new Verdict("HIT", "空库因缺少目标数据失败，同一测试仅在预存目标记录时通过");
    }

    static Verdict databaseCleanup(Map<String, Object> material) {
        String marker = material.get("testDataMarker") == null ? null : text(material, "testDataMarker");
        if (marker != null) {
            text(material, "cleanupPlanRef");
        }
        var jobs = new HashSet<String>();
        var exits = new HashSet<String>();
        var scopes = new HashSet<String>();
        var residues = new ArrayList<String>();
        boolean incomplete = false;
        for (var execution : objects(material.get("executions"))) {
            if (!jobs.add(text(execution, "jobId"))) {
                throw Problem.bad("清理报告重复引用同一个 CI 任务");
            }
            text(execution, "artifact");
            scopes.add(text(execution, "inventoryScopeRef"));
            String exit = text(execution, "exit");
            if (!Set.of("NORMAL", "FAILURE").contains(exit)) {
                throw Problem.bad("无效的清理样本退出方式");
            }
            if (!flag(execution, "isolated") || !flag(execution, "inventoryComplete")) {
                incomplete = true;
                continue;
            }
            exits.add(exit);
            var before = inventory(execution, "before");
            var after = inventory(execution, "after");
            before.forEach((row, hash) -> {
                if (!hash.equals(after.get(row))) {
                    residues.add(row.table + "/" + row.key);
                }
            });
            after.keySet().stream().filter(row -> !before.containsKey(row)).forEach(row -> {
                if (marker == null || !row.key.startsWith(marker) && !row.key.endsWith(marker)) {
                    residues.add(row.table + "/" + row.key);
                }
            });
        }
        if (!residues.isEmpty()) {
            var examples = residues.stream().distinct().sorted().limit(5).toList();
            return new Verdict("HIT", "发现已有记录变更或未标记残留：" + String.join("、", examples));
        }
        if (incomplete || scopes.size() != 1 || !exits.containsAll(Set.of("NORMAL", "FAILURE"))) {
            return uncovered("缺少同一清单范围内正常及异常退出后的完整数据");
        }
        return new Verdict("PASS", "正常及失败退出均未改动原记录，新增记录已清理或有明确标记与清理方案");
    }

    private record Row(String table, String key) {}

    private static Map<Row, String> inventory(Map<String, Object> execution, String field) {
        var rows = new HashMap<Row, String>();
        for (var entry : objects(execution.get(field))) {
            var key = new Row(text(entry, "table"), text(entry, "key"));
            if (rows.putIfAbsent(key, digest(entry, "rowSha256")) != null) {
                throw Problem.bad("数据库状态中存在重复记录");
            }
        }
        return rows;
    }

    private static String outcome(Map<String, Object> run) {
        String outcome = text(run, "outcome");
        if (!Set.of("PASSED", "ASSERTION_FAILURE", "INFRASTRUCTURE_FAILURE").contains(outcome)) {
            throw Problem.bad("无法识别 CI 执行结论");
        }
        return outcome;
    }

    private static String digest(Map<String, Object> data, String key) {
        String value = text(data, key);
        if (!SHA256.matcher(value).matches()) {
            throw Problem.bad("无效的 SHA-256 " + key);
        }
        return value;
    }

    private static Verdict uncovered(String reason) {
        return new Verdict("NOT_COVERED", reason);
    }
}
