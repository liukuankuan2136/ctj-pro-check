package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.map;
import static com.procheck.cloud.Values.number;
import static com.procheck.cloud.Values.object;
import static com.procheck.cloud.Values.objects;

/** 根据已登记契约和隔离测试的响应、状态变化评估请求边界。 */
final class RequestContractEvidence {
    private static final Set<String> DIMENSIONS = Set.of("REQUIRED", "TYPE", "LENGTH", "RANGE", "STATE");
    private static final Set<String> LIMIT_DECISIONS = Set.of("REJECTED", "DEFERRED", "SAFE_NOOP");

    private RequestContractEvidence() {}

    static Verdict inputValidation(Map<String, Object> material) {
        provenance(material);
        text(material, "schemaRef");
        text(material, "boundaryRef");
        var dimensions = declaredDimensions(material.get("validationDimensions"));
        var cases = new LinkedHashMap<String, InputCase>();
        var invalid = new LinkedHashSet<String>();
        boolean validControl = false;
        for (var row : objects(material.get("caseContracts"))) {
            String id = text(row, "case");
            String dimension = text(row, "dimension");
            String expected = choice(row, "expectedDecision", Set.of("ACCEPTED", "REJECTED"));
            long effects = nonnegative(row, "expectedEffects");
            boolean accepts = "ACCEPTED".equals(expected);
            if (!dimensions.contains(dimension) || (!accepts && effects != 0)
                    || cases.putIfAbsent(id, new InputCase(expected, effects)) != null) {
                throw Problem.bad("输入用例未登记、重复或拒绝用例声明了副作用 " + id);
            }
            if (!accepts) {
                invalid.add(dimension);
            }
            validControl |= accepts;
        }
        if (!validControl || !invalid.containsAll(dimensions)) {
            return new Verdict("NOT_COVERED", "缺少合法输入对照或已登记校验维度的拒绝用例");
        }
        var before = inputCases(object(material.get("baseline")), cases);
        var current = inputCases(object(material.get("current")), cases);
        return compare(before, current, cases.keySet(), "合法输入和已登记的无效边界符合响应与副作用契约");
    }

    static Verdict duplicateRequests(Map<String, Object> material) {
        provenance(material);
        text(material, "resourceOperationRef");
        text(material, "deduplicationKeyRef");
        long replayWindow = positive(material, "replayWindowMs");
        boolean capped = flag(material, "hasRateLimit");
        var cases = new LinkedHashMap<String, Window>();
        cases.put("REPLAY", new Window(replayWindow, 1, null));
        if (capped) {
            text(material, "rateScopeRef");
            cases.put("RATE_LIMIT", new Window(positive(material, "rateWindowMs"), positive(material, "maximumEffects"),
                    choice(material, "expectedLimitDecision", LIMIT_DECISIONS)));
        }
        var before = repetitions(object(material.get("baseline")), cases);
        var current = repetitions(object(material.get("current")), cases);
        return compare(before, current, cases.keySet(), "已登记的重复请求及限额测试均符合实际副作用契约");
    }

    private record InputCase(String expectedDecision, long expectedEffects) {}
    private record Window(long length, long maximumEffects, String expectedDecision) {}
    private record Result(String status, String reason) {}

    private static Map<String, Result> inputCases(Map<String, Object> side, Map<String, InputCase> expected) {
        text(side, "runRef");
        var observed = new LinkedHashMap<String, Result>();
        for (var test : objects(side.get("cases"))) {
            String id = text(test, "case");
            var contract = expected.get(id);
            if (contract == null || observed.containsKey(id)) {
                throw Problem.bad("未登记或重复的输入用例 " + id);
            }
            text(test, "responseRef");
            text(test, "stateObservationRef");
            String decision = choice(test, "observedDecision", Set.of("ACCEPTED", "REJECTED", "UNKNOWN"));
            if (!flag(test, "isolationVerified") || !flag(test, "observationComplete") || "UNKNOWN".equals(decision)) {
                observed.put(id, new Result("NOT_COVERED", "无法确认实际处理结果及业务状态 " + id));
                continue;
            }
            long effects = delta(test);
            if (!contract.expectedDecision().equals(decision) || contract.expectedEffects() != effects) {
                observed.put(id, new Result("HIT", "用例 " + id + " 的响应或实际副作用偏离登记校验契约"));
            } else {
                observed.put(id, new Result("PASS", "输入用例符合登记契约 " + id));
            }
        }
        return observed;
    }

    private static Map<String, Result> repetitions(Map<String, Object> side, Map<String, Window> expected) {
        text(side, "runRef");
        var result = new LinkedHashMap<String, Result>();
        for (var test : objects(side.get("cases"))) {
            String id = text(test, "case");
            var policy = expected.get(id);
            if (policy == null || result.containsKey(id)) {
                throw Problem.bad("未登记或重复的请求窗口 " + id);
            }
            text(test, "responseTraceRef");
            text(test, "stateObservationRef");
            text(test, "operationScopeRef");
            long attempts = positive(test, "attempts");
            long keys = positive(test, "operationKeyCount");
            if (!flag(test, "isolationVerified") || !flag(test, "observationComplete")
                    || !flag(test, "samePolicyScope") || !flag(test, "controlAccepted")
                    || nonnegative(test, "elapsedMs") >= policy.length()
                    || attempts <= policy.maximumEffects() || keys != ("REPLAY".equals(id) ? 1 : attempts)) {
                result.put(id, new Result("NOT_COVERED", "未在登记窗口及资源范围内证实受控重复请求 " + id));
                continue;
            }
            long effects = delta(test);
            if (effects > policy.maximumEffects()) {
                result.put(id, new Result("HIT", "窗口 " + id + " 的实际副作用 " + effects + " 次超出允许范围"));
            } else if (effects == 0) {
                result.put(id, new Result("NOT_COVERED", "未观察到首次合法操作的业务副作用 " + id));
            } else if (policy.expectedDecision() != null) {
                String decision = Values.str(test, "observedLimitDecision");
                if (decision == null || "UNKNOWN".equals(decision)) {
                    result.put(id, new Result("NOT_COVERED", "缺少限额后的实际处理结果 " + id));
                } else if (!policy.expectedDecision().equals(decision)) {
                    result.put(id, new Result("HIT", "窗口 " + id + " 的超限处理与已登记契约不符"));
                } else {
                    result.put(id, new Result("PASS", "超限处理结果和实际副作用符合契约"));
                }
            } else {
                result.put(id, new Result("PASS", "窗口 " + id + " 的实际副作用符合契约"));
            }
        }
        return result;
    }

    private static Verdict compare(Map<String, Result> before, Map<String, Result> current, Set<String> required, String pass) {
        var violations = new LinkedHashSet<String>();
        var uncovered = new LinkedHashSet<String>();
        boolean introduced = false;
        boolean baselineCovered = true;
        for (var id : required) {
            var observed = current.get(id);
            if (observed == null || "NOT_COVERED".equals(observed.status())) {
                uncovered.add(id);
            } else if ("HIT".equals(observed.status())) {
                violations.add(observed.reason());
                var previous = before.get(id);
                baselineCovered &= previous != null && !"NOT_COVERED".equals(previous.status());
                introduced |= previous != null && "PASS".equals(previous.status());
            }
        }
        var facts = map("baselineComplete", baselineCovered, "newViolation", introduced, "uncoveredCases", List.copyOf(uncovered));
        if (!violations.isEmpty()) {
            return new Verdict("HIT", String.join("；", violations.stream().limit(10).toList()), false, facts);
        }
        return uncovered.isEmpty() ? new Verdict("PASS", pass, false, facts)
                : new Verdict("NOT_COVERED", "缺少完整的隔离观察 " + uncovered, false, facts);
    }

    private static void provenance(Map<String, Object> material) {
        for (String field : List.of("jobId", "artifact", "testCase", "operationContractRef")) {
            text(material, field);
        }
    }

    private static long delta(Map<String, Object> data) {
        long before = nonnegative(data, "effectsBefore");
        long after = nonnegative(data, "effectsAfter");
        if (after < before) {
            throw Problem.bad("副作用累计计数不应倒退");
        }
        return after - before;
    }

    private static long positive(Map<String, Object> data, String key) {
        long value = nonnegative(data, key);
        if (value == 0) {
            throw Problem.bad("请求边界证据需要正整数 " + key);
        }
        return value;
    }

    private static long nonnegative(Map<String, Object> data, String key) {
        long value = number(data, key);
        if (value < 0) {
            throw Problem.bad("请求边界证据需要非负整数 " + key);
        }
        return value;
    }

    private static String choice(Map<String, Object> data, String key, Set<String> choices) {
        String value = text(data, key);
        if (!choices.contains(value)) {
            throw Problem.bad("无效请求边界证据字段 " + key);
        }
        return value;
    }

    private static Set<String> declaredDimensions(Object raw) {
        if (!(raw instanceof List<?> list) || list.isEmpty()) {
            throw Problem.bad("需要登记有效性检查维度");
        }
        var result = new LinkedHashSet<String>();
        for (var value : list) {
            if (!(value instanceof String name) || !DIMENSIONS.contains(name) || !result.add(name)) {
                throw Problem.bad("校验维度不适用、无效或重复");
            }
        }
        return result;
    }
}
