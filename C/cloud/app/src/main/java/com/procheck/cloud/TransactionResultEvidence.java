package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.objects;

/** 在异常和成功路径的独立读回中校验持久化终态。 */
final class TransactionResultEvidence {
    private static final Set<String> ROLLBACK_ACTIONS = Set.of("EXPLICIT_ROLLBACK", "ROLLBACK_ONLY", "RETHROWN_FOR_ROLLBACK");

    private TransactionResultEvidence() {}

    static Verdict verify(Map<String, Object> material) {
        for (String field : List.of("jobId", "artifact", "testCase", "scenario", "inputBoundary", "assertion",
                "transactionEntry", "databaseVersion", "failureFixtureRef")) {
            text(material, field);
        }
        if (material.get("transactionContractRef") == null) {
            return new Verdict("NOT_COVERED", "缺少事务的原子性或部分持久化契约");
        }
        text(material, "transactionContractRef");
        Set<String> successful = ids(material, "successfulWrites");
        if (successful.size() < 2) {
            throw Problem.bad("事务测试至少需要两个可区分的写入步骤");
        }
        String policy = choice(material, "failurePolicy", "ATOMIC_ROLLBACK", "APPROVED_PARTIAL");
        Set<String> retention = policy.equals("ATOMIC_ROLLBACK") ? Set.of() : ids(material, "approvedRetainedWrites");
        if (!successful.containsAll(retention) || retention.equals(successful)
                || policy.equals("APPROVED_PARTIAL") && retention.isEmpty()) {
            throw Problem.bad("批准保留的写入应是成功路径的严格子集");
        }
        var covered = new HashSet<String>();
        var failures = new ArrayList<String>();
        for (var sample : objects(material.get("samples"))) {
            String flow = choice(sample, "path", "SUCCESS", "CAUGHT_FAILURE");
            String reference = text(sample, "observationRef");
            if (!flag(sample, "readOutsideTransaction") || !flag(sample, "finishedExecution")) {
                continue;
            }
            Set<String> observedBefore = ids(sample, "rowsBefore");
            Set<String> observedAfter = ids(sample, "persistedRowsAfter");
            if (!Collections.disjoint(observedBefore, successful)) {
                continue;
            }
            String action = choice(sample, "transactionAction", "COMMITTED", "EXPLICIT_ROLLBACK",
                    "ROLLBACK_ONLY", "RETHROWN_FOR_ROLLBACK", "NO_ROLLBACK_ACTION");
            boolean failure = flow.equals("CAUGHT_FAILURE");
            if (failure) {
                if (!flag(sample, "failureCaught") || !flag(sample, "priorWriteObserved")) {
                    continue;
                }
                text(sample, "caughtFailureRef");
            }
            covered.add(flow);
            var expected = new TreeSet<>(observedBefore);
            expected.addAll(failure ? retention : successful);
            if (!expected.equals(observedAfter)) {
                failures.add(reference + " 的持久化终态 " + observedAfter + " 与事务契约 " + expected + " 不符");
            }
            if (failure && policy.equals("ATOMIC_ROLLBACK") && !ROLLBACK_ACTIONS.contains(action)) {
                failures.add(reference + " 捕获异常后缺少回滚动作");
            } else if (!failure && !action.equals("COMMITTED")) {
                failures.add(reference + " 的正向对照未提交事务");
            }
        }
        if (!failures.isEmpty()) {
            return new Verdict("HIT", String.join("；", failures));
        }
        return covered.containsAll(Set.of("SUCCESS", "CAUGHT_FAILURE"))
                ? new Verdict("PASS", "成功和捕获异常后的实际持久化满足事务契约")
                : new Verdict("NOT_COVERED", "需要成功对照、捕获异常前的写入观察及事务外终态");
    }

    private static Set<String> ids(Map<String, Object> data, String key) {
        if (!(data.get(key) instanceof List<?> values)
                || values.stream().anyMatch(item -> !(item instanceof String value) || value.isBlank())) {
            throw Problem.bad("事务证据需要持久化记录标识列表 " + key);
        }
        var result = new TreeSet<String>();
        for (Object value : values) {
            if (!result.add((String) value)) {
                throw Problem.bad("事务证据存在重复记录标识 " + key);
            }
        }
        return result;
    }

    private static String choice(Map<String, Object> data, String key, String... values) {
        String selected = text(data, key);
        if (!List.of(values).contains(selected)) {
            throw Problem.bad("无法识别的事务证据字段 " + key);
        }
        return selected;
    }
}
