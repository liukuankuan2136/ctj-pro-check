package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.math.BigInteger;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.number;
import static com.procheck.cloud.Values.object;

/** 校验提交前的质量记录以及目标 JVM 的实际观测。 */
final class OperationalEvidence {
    private OperationalEvidence() {}

    static Verdict coverage(Map<String, Object> material) {
        String scope = text(material, "coverageScope");
        if (!Set.of("CORE", "GENERAL").contains(scope)) {
            throw Problem.bad("覆盖率范围必须是 CORE 或 GENERAL");
        }
        for (String field : Set.of("jobId", "artifact", "inventoryRef", "measurementTool")) {
            text(material, field);
        }
        if (!flag(material, "inventoryComplete")) {
            return new Verdict("NOT_COVERED", "测量清单没有覆盖到登记的模块范围");
        }
        Map<String, Object> statements;
        String unit = text(material, "statementMeasurement");
        switch (unit) {
            case "STATEMENT" -> statements = object(material.get("statements"));
            case "LINE" -> {
                if (material.get("statementMapping") == null) {
                    return new Verdict("NOT_COVERED", "仅有行覆盖率且缺少语句与行的可核对映射");
                }
                statements = object(material.get("statementMapping"));
                text(statements, "mappingRef");
                if (!flag(statements, "verified")) {
                    return new Verdict("NOT_COVERED", "行到语句的映射仍未确认");
                }
            }
            default -> throw Problem.bad("不支持的语句覆盖率测量口径");
        }
        var statement = counts(statements);
        if (statement.total == 0) {
            return new Verdict("NOT_COVERED", "语句计数没有可信分母");
        }
        if (scope.equals("GENERAL")) {
            return statement.atLeast(70)
                    ? new Verdict("PASS", "语句覆盖率达到 70%：" + statement)
                    : new Verdict("HIT", "语句覆盖率低于 70%：" + statement);
        }
        var branch = material.get("branches") == null ? null : counts(object(material.get("branches")));
        if (!statement.atLeast(100) || branch != null && branch.total > 0 && !branch.atLeast(100)) {
            return new Verdict("HIT", "核心模块语句或分支覆盖率低于 100%，语句 " + statement
                    + "，分支 " + (branch == null ? "缺少计数" : branch));
        }
        if (branch == null || branch.total == 0) {
            return new Verdict("NOT_COVERED", "核心模块缺少可核对的分支覆盖率分母");
        }
        return new Verdict("PASS", "核心模块语句和分支覆盖率均为 100%，语句 " + statement + "，分支 " + branch);
    }

    static Verdict unitTestHandoff(Map<String, Object> material) {
        text(material, "handoffRef");
        text(material, "pipelineHistoryRef");
        var handoff = instant(material, "handoffAt");
        if (material.get("successfulUnitTest") != null) {
            var successful = object(material.get("successfulUnitTest"));
            text(successful, "jobId");
            text(successful, "artifact");
            Instant completed = instant(successful, "completedAt");
            if (completed.isBefore(handoff)) {
                return new Verdict("PASS", "同一候选版本的单测任务在提测时间前通过");
            }
            if (completed.equals(handoff)) {
                return new Verdict("NOT_COVERED", "单测完成与提测记录时间相同，无法确认先后");
            }
        }
        if (!flag(material, "historyCompleteThroughHandoff")) {
            return new Verdict("NOT_COVERED", "缺少覆盖提测前时间段的完整任务历史");
        }
        return new Verdict("HIT", "完整任务历史未显示同一候选版本在提测前有单测通过");
    }

    static Verdict heapDump(Map<String, Object> material) {
        text(material, "jvmVersion");
        String method = text(material, "observationMethod");
        text(material, "observationRef");
        if (!Set.of("LIVE_JVM", "CONTROLLED_OOM_DRILL").contains(method)) {
            return new Verdict("NOT_COVERED", "启动模板缺少目标 JVM 的实际生效观测");
        }
        if (!flag(material, "heapDumpOnOutOfMemoryError")) {
            return new Verdict("HIT", "目标 JVM 的 HeapDumpOnOutOfMemoryError 未生效");
        }
        if (material.get("targetDirectory") == null) {
            return new Verdict("NOT_COVERED", "缺少转储目标目录的写权限、容量和授权访问记录");
        }
        var directory = object(material.get("targetDirectory"));
        text(directory, "path");
        text(directory, "inspectionRef");
        text(directory, "capacityPolicyRef");
        boolean writable = flag(directory, "writableByProcess");
        boolean restricted = flag(directory, "restrictedToAuthorizedReaders");
        long available = number(directory, "availableBytes");
        long required = number(directory, "requiredBytes");
        if (available < 0 || required <= 0) {
            throw Problem.bad("无效的转储容量与要求字节数");
        }
        if (!writable || !restricted || available < required) {
            return new Verdict("HIT", "转储目录写入、容量或访问授权不满足要求，可用/需要字节数 "
                    + available + "/" + required + "，进程可写=" + writable + "，访问受限=" + restricted);
        }
        return new Verdict("PASS", "目标 JVM 的转储参数已生效，目标目录满足写入、容量和访问授权要求");
    }

    private record Counts(long covered, long total) {
        boolean atLeast(int percent) {
            return BigInteger.valueOf(covered).multiply(BigInteger.valueOf(100))
                    .compareTo(BigInteger.valueOf(total).multiply(BigInteger.valueOf(percent))) >= 0;
        }

        @Override public String toString() { return covered + "/" + total; }
    }

    private static Counts counts(Map<String, Object> material) {
        long covered = number(material, "covered");
        long total = number(material, "total");
        if (covered < 0 || total < covered) {
            throw Problem.bad("无效的覆盖率原始计数");
        }
        return new Counts(covered, total);
    }

    private static Instant instant(Map<String, Object> material, String field) {
        try {
            var value = Instant.parse(text(material, field));
            if (!value.isAfter(Instant.now())) {
                return value;
            }
        } catch (DateTimeParseException ignored) {
            // 保持证据 API 的字段错误格式。
        }
        throw Problem.bad("证据时间字段必须是已发生的 ISO-8601 时间 " + field);
    }
}
