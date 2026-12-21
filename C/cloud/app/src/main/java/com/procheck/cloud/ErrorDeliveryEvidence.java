package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.objects;

/** 核对实际客户端提示和依赖错误的传播记录。 */
final class ErrorDeliveryEvidence {
    private record Presentation(String action, boolean diagnosticRequired) {}

    private ErrorDeliveryEvidence() {}

    static Verdict userTip(Map<String, Object> material) {
        execution(material);
        if (material.get("presentationPolicyRef") == null) {
            return new Verdict("NOT_COVERED", "缺少客户端错误提示和诊断字段的契约");
        }
        text(material, "presentationPolicyRef");
        var expected = new HashMap<List<String>, Presentation>();
        for (var item : objects(material.get("presentations"))) {
            var target = presentationKey(item);
            if (expected.putIfAbsent(target, new Presentation(text(item, "actionFragment"),
                    flag(item, "diagnosticRequired"))) != null) {
                throw Problem.bad("客户端提示场景与语言重复登记");
            }
        }
        var covered = new HashSet<List<String>>();
        var failures = new ArrayList<String>();
        for (var sample : objects(material.get("samples"))) {
            var key = presentationKey(sample);
            Presentation criteria = expected.get(key);
            if (criteria == null) {
                throw Problem.bad("客户端提示观察不属于已登记场景");
            }
            if (!available(sample)) {
                continue;
            }
            String response = text(sample, "responseRef");
            text(sample, "displayRef");
            String code = text(sample, "responseCode");
            if (!(sample.get("shownText") instanceof String shown)) {
                continue;
            }
            covered.add(key);
            if (shown.isBlank() || shown.strip().equals(code) || !shown.contains(criteria.action())) {
                failures.add(response + " 的界面缺少已登记的用户操作提示");
            }
            if (criteria.diagnosticRequired() && !code.equals(sample.get("diagnosticCode"))) {
                failures.add(response + " 无法从约定诊断位置追溯响应码");
            }
        }
        return conclude(failures, !expected.isEmpty() && covered.containsAll(expected.keySet()),
                "缺少契约范围内错误响应和相应语言的实际展示记录",
                "界面展示可操作的提示，约定的诊断位置可追溯错误码");
    }

    static Verdict dependency(Map<String, Object> material) {
        execution(material);
        text(material, "dependencyId");
        if (material.get("mappingRef") == null) {
            return new Verdict("NOT_COVERED", "缺少依赖错误码映射及未知错误兜底契约");
        }
        text(material, "mappingRef");
        String fallback = text(material, "unknownCodeFallback");
        boolean requireCause = flag(material, "requireExceptionCause");
        var mappings = new HashMap<String, String>();
        for (var row : objects(material.get("mappings"))) {
            if (mappings.putIfAbsent(text(row, "upstreamCode"), text(row, "localCode")) != null) {
                throw Problem.bad("依赖错误码重复登记");
            }
        }
        var covered = new HashSet<String>();
        var failures = new ArrayList<String>();
        boolean unknown = false;
        for (var sample : objects(material.get("samples"))) {
            if (!available(sample)) {
                continue;
            }
            String remote = text(sample, "upstreamCode");
            String reference = text(sample, "dependencyTraceRef");
            String observed = text(sample, "observedLocalCode");
            text(sample, "localTraceRef");
            unknown |= !mappings.containsKey(remote);
            covered.add(remote);
            String expected = mappings.getOrDefault(remote, fallback);
            if (!observed.equals(expected)) {
                failures.add(reference + " 将 " + remote + " 映射为 " + observed + "，契约为 " + expected);
            }
            if (!remote.equals(sample.get("diagnosticOriginalCode"))
                    || requireCause && !causeChain(sample).contains(remote)) {
                failures.add(reference + " 缺少可追溯的第三方原始码或异常因果链");
            }
        }
        return conclude(failures, mappings.size() >= 2 && covered.containsAll(mappings.keySet()) && unknown,
                "需要至少两个登记错误和一个未知错误的实际映射与诊断记录",
                "登记及未知依赖错误均符合映射和诊断契约");
    }

    private static List<String> presentationKey(Map<String, Object> data) {
        return List.of(text(data, "errorScenario"), text(data, "locale"));
    }

    private static List<String> causeChain(Map<String, Object> data) {
        if (!(data.get("causeCodes") instanceof List<?> codes)
                || codes.stream().anyMatch(value -> !(value instanceof String))) {
            throw Problem.bad("依赖传播样本应提供实际捕获的异常因果链");
        }
        return codes.stream().map(String.class::cast).toList();
    }

    private static void execution(Map<String, Object> material) {
        for (String field : List.of("jobId", "artifact", "testCase", "scenario", "inputBoundary", "assertion")) {
            text(material, field);
        }
    }

    private static boolean available(Map<String, Object> sample) {
        String outcome = text(sample, "observationStatus");
        if (!Set.of("OBSERVED", "NOT_EXECUTED", "INFRASTRUCTURE_FAILURE").contains(outcome)) {
            throw Problem.bad("无法识别错误处理样本的观察状态");
        }
        return outcome.equals("OBSERVED");
    }

    private static Verdict conclude(List<String> failures, boolean complete, String gap, String success) {
        if (!failures.isEmpty()) {
            return new Verdict("HIT", String.join("；", failures) + (complete ? "" : "。覆盖缺口：" + gap));
        }
        return complete ? new Verdict("PASS", success) : new Verdict("NOT_COVERED", gap);
    }
}
