package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;
import com.procheck.engine.JavaApiEnumReturn;

import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.map;
import static com.procheck.cloud.Values.objects;

/** 核对同一个旧消费者读取基准与待审制品所产出响应的结果。 */
final class ApiEnumCompatibilityEvidence {
    private static final Set<String> OUTCOMES = Set.of("READ", "UNKNOWN_ENUM", "ENUM_VALUE_CHANGED", "OTHER_ERROR", "NOT_RUN");

    private ApiEnumCompatibilityEvidence() {}

    static Verdict assess(Map<String, Object> material) {
        for (String field : List.of("jobId", "artifact", "releasedConsumerRef", "baselineProducerRef",
                "candidateProducerRef", "codec", "responseContractRef")) {
            text(material, field);
        }
        if (!JavaApiEnumReturn.validTarget(text(material, "apiMethod"))) {
            throw Problem.bad("无效的公开 API 方法签名");
        }
        var required = new LinkedHashSet<String>();
        if (!(material.get("requiredCases") instanceof List<?> cases)) {
            throw Problem.bad("需要登记旧消费者必须读取的响应场景");
        }
        for (var item : cases) {
            if (!(item instanceof String name) || name.isBlank() || name.length() > 200 || !required.add(name)) {
                throw Problem.bad("兼容场景无效或重复");
            }
        }
        var seen = new LinkedHashSet<String>();
        var failures = new LinkedHashSet<String>();
        var introduced = new LinkedHashSet<String>();
        boolean complete = flag(material, "scenarioCoverageComplete") && !required.isEmpty();
        for (var sample : objects(material.get("samples"))) {
            String scenario = text(sample, "responseCase");
            if (!required.contains(scenario) || !seen.add(scenario)) {
                throw Problem.bad("响应场景未登记或重复 " + scenario);
            }
            for (String field : List.of("baselinePayloadRef", "candidatePayloadRef", "observationRef")) {
                text(sample, field);
            }
            String baseline = outcome(sample, "baselineOutcome");
            String candidate = outcome(sample, "candidateOutcome");
            if (unknown(baseline) || unknown(candidate)) {
                complete = false;
            }
            if (enumFailure(candidate)) {
                failures.add(scenario + "（" + candidate + "）");
                if ("READ".equals(baseline)) {
                    introduced.add(scenario);
                }
            }
        }
        boolean fullyCompared = complete && seen.equals(required);
        var facts = map("baselineComplete", fullyCompared, "newViolation", !introduced.isEmpty(),
                "failedResponseCases", List.copyOf(failures));
        if (!failures.isEmpty()) {
            return new Verdict("HIT", "旧消费者无法按枚举契约读取新响应：" + String.join("、", failures), false, facts);
        }
        return fullyCompared ? new Verdict("PASS", "旧消费者按响应契约读取了已登记的新响应", false, facts)
                : new Verdict("NOT_COVERED", "缺少完整的已发布消费者、响应场景或编解码结果", false, facts);
    }

    private static String outcome(Map<String, Object> sample, String field) {
        String outcome = text(sample, field);
        if (!OUTCOMES.contains(outcome)) {
            throw Problem.bad("无效的反序列化结果 " + field);
        }
        return outcome;
    }

    private static boolean enumFailure(String outcome) {
        return "UNKNOWN_ENUM".equals(outcome) || "ENUM_VALUE_CHANGED".equals(outcome);
    }

    private static boolean unknown(String outcome) {
        return "OTHER_ERROR".equals(outcome) || "NOT_RUN".equals(outcome);
    }
}
