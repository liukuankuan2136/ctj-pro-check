package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.objects;

/** 对照真实序列流和可变子对象的观察记录核验对象契约。 */
final class ObjectContractEvidence {
    private ObjectContractEvidence() {}

    static Verdict serialization(Map<String, Object> material) {
        if (!executed(material)) {
            return new Verdict("NOT_COVERED", "缺少目标 JDK 的历史序列流读取记录");
        }
        text(material, "serializedClass");
        if (material.get("releaseMatrixRef") == null) {
            return new Verdict("NOT_COVERED", "缺少已发布序列化版本和兼容矩阵");
        }
        text(material, "releaseMatrixRef");
        boolean migration = choice(material, "upgradePolicy", "COMPATIBLE", "APPROVED_MIGRATION")
                .equals("APPROVED_MIGRATION");
        if (migration && material.get("approvalRef") == null) {
            return new Verdict("NOT_COVERED", "缺少不兼容升级审批记录");
        }
        if (migration) {
            text(material, "approvalRef");
        }
        long currentUid = uid(material, "currentUid");
        var expected = keys(material, "requiredPublishedVersions");
        var seen = new LinkedHashSet<String>();
        var failures = new ArrayList<String>();
        boolean complete = true;
        for (var sample : objects(material.get("samples"))) {
            String release = text(sample, "publishedVersion");
            if (!expected.contains(release) || !seen.add(release)) {
                throw Problem.bad("历史序列流版本未登记或重复提交 " + release);
            }
            text(sample, "sampleRef");
            if (!text(sample, "sha256").matches("[a-fA-F0-9]{64}")) {
                throw Problem.bad("历史序列流缺少有效的 SHA-256 摘要");
            }
            long oldUid = uid(sample, "releasedUid");
            String outcome = choice(sample, "readOutcome", "READ", "UID_REJECTED", "ERROR");
            if (outcome.equals("ERROR") && (migration || oldUid == currentUid)) {
                complete = false;
                continue;
            }
            if (migration) {
                text(sample, "migrationTestRef");
                if (oldUid == currentUid || !outcome.equals("UID_REJECTED") || !flag(sample, "migrationPreservesFields")) {
                    failures.add(release + " 未验证 UID 隔离和历史字段迁移");
                }
            } else if (oldUid != currentUid || !outcome.equals("READ") || !flag(sample, "requiredFieldsPreserved")) {
                failures.add(release + " 的历史序列流 UID、读取结果或字段值违反兼容契约");
            }
        }
        var result = conclude(failures, complete && seen.containsAll(expected), "缺少可确认的历史序列流测试",
                migration ? "历史 UID 已隔离，审批迁移用例保留了必需字段"
                        : "历史序列流使用兼容 UID 可读取，并保留必需字段");
        return migration ? new Verdict(result.status(), result.reason(), true) : result;
    }

    static Verdict copy(Map<String, Object> material) {
        if (!executed(material)) {
            return new Verdict("NOT_COVERED", "缺少目标 JDK 的实际对象复制测试");
        }
        choice(material, "copyOperation", "CLONE", "COPY_CONSTRUCTOR", "FACTORY");
        if (material.get("copyPolicyRef") == null) {
            return new Verdict("NOT_COVERED", "缺少复制和共享的业务契约");
        }
        text(material, "copyPolicyRef");
        var expected = keys(material, "requiredFields");
        var seen = new LinkedHashSet<String>();
        var failures = new ArrayList<String>();
        boolean complete = true;
        for (var sample : objects(material.get("samples"))) {
            String field = text(sample, "fieldPath");
            if (!expected.contains(field) || !seen.add(field)) {
                throw Problem.bad("复制字段未登记或重复提交 " + field);
            }
            text(sample, "observationRef");
            String policy = choice(sample, "ownership", "ISOLATED_MUTABLE", "SHARED_IMMUTABLE");
            String originalBefore = text(sample, "originalBefore");
            String copyBefore = text(sample, "copyBefore");
            boolean sameReference = flag(sample, "sameReference");
            if (!originalBefore.equals(copyBefore)) {
                failures.add(field + " 在复制完成时值已与原件不同");
            }
            if (policy.equals("ISOLATED_MUTABLE")) {
                String originalAfter = text(sample, "originalAfter");
                String copyAfter = text(sample, "copyAfter");
                if (sameReference || !originalBefore.equals(originalAfter)) {
                    failures.add(field + " 在复制后仍共享可变对象，或修改副本影响了原件");
                } else if (!flag(sample, "mutationObserved") || copyBefore.equals(copyAfter)) {
                    complete = false;
                }
            } else {
                text(sample, "immutabilityRef");
            }
        }
        return conclude(failures, complete && seen.containsAll(expected), "缺少字段观察或可验证的副本变更",
                "复制值和可变子对象隔离符合契约，共享字段有不可变依据");
    }

    private static boolean executed(Map<String, Object> material) {
        for (String field : List.of("jobId", "artifact", "jdkVersion", "testCase", "scenario", "inputBoundary", "assertion")) {
            text(material, field);
        }
        return flag(material, "executed");
    }

    private static Set<String> keys(Map<String, Object> material, String key) {
        if (!(material.get(key) instanceof List<?> values) || values.isEmpty()
                || values.stream().anyMatch(value -> !(value instanceof String name) || name.isBlank())) {
            throw Problem.bad("缺少明确的证据范围 " + key);
        }
        var result = new LinkedHashSet<String>();
        for (Object value : values) {
            if (!result.add((String) value)) {
                throw Problem.bad("证据范围重复 " + key);
            }
        }
        return result;
    }

    private static long uid(Map<String, Object> data, String key) {
        try {
            return Long.parseLong(text(data, key));
        } catch (NumberFormatException e) {
            throw Problem.bad("序列化 UID 需要用十进制字符串表示 Java long");
        }
    }

    private static String choice(Map<String, Object> material, String key, String... allowed) {
        String value = text(material, key);
        if (!List.of(allowed).contains(value)) {
            throw Problem.bad("无法识别对象契约字段 " + key);
        }
        return value;
    }

    private static Verdict conclude(List<String> failures, boolean complete, String gap, String success) {
        if (!failures.isEmpty()) {
            return new Verdict("HIT", String.join("；", failures) + (complete ? "" : "。覆盖缺口：" + gap));
        }
        return complete ? new Verdict("PASS", success) : new Verdict("NOT_COVERED", gap);
    }
}
