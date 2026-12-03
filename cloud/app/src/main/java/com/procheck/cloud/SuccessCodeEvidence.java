package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.objects;

/** 用执行后的实际响应核对成功码值与字段存在性。 */
final class SuccessCodeEvidence {
    private SuccessCodeEvidence() {}

    static Verdict verify(Map<String, Object> material) {
        for (String field : List.of("jobId", "artifact", "testCase", "scenario", "inputBoundary", "assertion")) {
            text(material, field);
        }
        if (material.get("contractRef") == null) {
            return new Verdict("NOT_COVERED", "缺少成功响应是否填写错误码的契约");
        }
        text(material, "contractRef");
        String contract = text(material, "successCodePolicy");
        if (!Set.of("REQUIRED", "MAY_OMIT").contains(contract)) {
            throw Problem.bad("成功响应的错误码契约应声明必填或允许省略");
        }
        String fieldName = text(material, "codeField");
        var covered = new HashSet<String>();
        var references = new HashSet<String>();
        var failures = new ArrayList<String>();
        for (var sample : objects(material.get("samples"))) {
            String reference = text(sample, "responseRef");
            if (!references.add(reference)) {
                throw Problem.bad("成功码报告重复引用同一响应观察");
            }
            String path = text(sample, "inputScenario");
            if (!Set.of("SUCCESS", "ERROR").contains(path)) {
                throw Problem.bad("成功码样本必须关联成功或错误输入场景");
            }
            String outcome = text(sample, "outcome");
            if (!Set.of("RESPONDED", "INFRASTRUCTURE_FAILURE", "NOT_EXECUTED").contains(outcome)) {
                throw Problem.bad("无法识别成功码测试的执行结果");
            }
            if (!outcome.equals("RESPONDED") || !(sample.get("observedResponse") instanceof Map<?, ?> response)) {
                continue;
            }
            covered.add(path);
            boolean successCode = "00000".equals(response.get(fieldName));
            if (path.equals("ERROR") && successCode) {
                failures.add(reference + " 的错误响应复用了成功码");
            } else if (path.equals("SUCCESS") && !successCode
                    && (response.containsKey(fieldName) || contract.equals("REQUIRED"))) {
                failures.add(reference + " 的成功响应未返回字符串 00000");
            }
        }
        if (!failures.isEmpty()) {
            return new Verdict("HIT", String.join("；", failures));
        }
        return covered.containsAll(Set.of("SUCCESS", "ERROR"))
                ? new Verdict("PASS", "成功及错误响应符合已登记的错误码契约")
                : new Verdict("NOT_COVERED", "需要成功和错误两个路径的实际响应");
    }
}
