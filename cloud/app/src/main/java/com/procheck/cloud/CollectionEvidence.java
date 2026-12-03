package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.object;
import static com.procheck.cloud.Values.objects;

/** 对照调用方契约验证实际集合实现的写入与遍历记录。 */
final class CollectionEvidence {
    private CollectionEvidence() {}

    static Verdict collectorNullValues(Map<String, Object> material) {
        if (!executed(material)) {
            return new Verdict("NOT_COVERED", "缺少目标 JDK 的 toMap 实际执行");
        }
        text(material, "valueMapperRef");
        text(material, "pipelineRef");
        if (material.get("policyRef") == null) {
            return new Verdict("NOT_COVERED", "缺少 value mapper 产生空值时的调用契约");
        }
        text(material, "policyRef");
        String policy = choice(material, "nullPolicy", "FILTER", "USE_DEFAULT", "REJECT_INPUT");
        String replacement = policy.equals("USE_DEFAULT") ? text(material, "defaultValue") : null;
        var shapes = new HashSet<Boolean>();
        var failures = new ArrayList<String>();
        for (var sample : objects(material.get("samples"))) {
            String reference = text(sample, "observationRef");
            Map<String, String> expected = new HashMap<>();
            var keys = new HashSet<String>();
            boolean hadNull = false;
            boolean duplicate = false;
            for (var value : objects(sample.get("mappedValues"))) {
                String key = text(value, "key");
                duplicate |= !keys.add(key);
                if (!value.containsKey("value")) {
                    throw Problem.bad("toMap 样本需明确记录 value mapper 的原值，包括 null");
                }
                Object observed = value.get("value");
                if (observed == null) {
                    hadNull = true;
                    if (replacement != null) {
                        expected.put(key, replacement);
                    }
                } else if (observed instanceof String canonical) {
                    expected.put(key, canonical);
                } else {
                    throw Problem.bad("toMap 样本需将非空值表示为规范化字符串");
                }
            }
            if (duplicate || keys.isEmpty()) {
                continue;
            }
            String outcome = choice(sample, "outcome", "RETURNED", "NULL_VALUE_FAILURE", "REJECTED_INPUT", "UNRELATED_FAILURE");
            if (outcome.equals("UNRELATED_FAILURE")) {
                continue;
            }
            if (outcome.equals("RETURNED") && !(sample.get("observedMap") instanceof Map<?, ?>)) {
                continue;
            }
            shapes.add(hadNull);
            boolean deliberateRejection = hadNull && policy.equals("REJECT_INPUT");
            boolean conforms = deliberateRejection ? outcome.equals("REJECTED_INPUT")
                    : outcome.equals("RETURNED") && expected.equals(object(sample.get("observedMap")));
            if (!conforms) {
                failures.add(reference + " 的实际收集结果不符合空值契约 " + policy + "（" + outcome + "）");
            }
        }
        return conclude(failures, shapes.size() == 2, "缺少各自无重复键的零空值及有空值场景",
                "toMap 的实际空值和非空路径符合调用契约");
    }

    static Verdict sublistChanges(Map<String, Object> material) {
        if (!executed(material)) {
            return new Verdict("NOT_COVERED", "缺少目标 JDK 的父列表结构变化实测");
        }
        text(material, "implementation");
        text(material, "sublistPath");
        if (material.get("policyRef") == null) {
            return new Verdict("NOT_COVERED", "缺少父列表变化后副本或视图的使用契约");
        }
        text(material, "policyRef");
        String policy = choice(material, "viewPolicy", "DETACHED_COPY", "REBOUND_VIEW");
        var shapes = new HashSet<String>();
        var failures = new ArrayList<String>();
        for (var sample : objects(material.get("samples"))) {
            String reference = text(sample, "observationRef");
            String operation = choice(sample, "parentChange", "ADD", "REMOVE");
            var before = sequence(sample, "parentBefore");
            var after = new ArrayList<>(before);
            int from = index(sample, "from");
            int to = index(sample, "to");
            int change = index(sample, "changeIndex");
            if (from >= to || to > before.size() || change > before.size()
                    || operation.equals("REMOVE") && change == before.size()) {
                throw Problem.bad("父子列表样本的下标超出范围");
            }
            if (operation.equals("ADD")) {
                after.add(change, text(sample, "addedValue"));
            } else {
                after.remove(change);
            }
            if (!after.equals(sequence(sample, "parentAfterChange"))) {
                continue;
            }
            String outcome = choice(sample, "outcome", "ACCESSED", "CONCURRENT_MODIFICATION", "UNRELATED_FAILURE");
            if (outcome.equals("UNRELATED_FAILURE") || policy.equals("REBOUND_VIEW") && to > after.size()) {
                continue;
            }
            shapes.add(operation);
            if (outcome.equals("CONCURRENT_MODIFICATION")) {
                failures.add(reference + "：父列表 " + operation + " 后实际访问视图失败");
                continue;
            }
            boolean detached = policy.equals("DETACHED_COPY");
            var expectedView = new ArrayList<>((detached ? before : after).subList(from, to));
            boolean correctRead = expectedView.equals(sequence(sample, "observedView"));
            String replacement = text(sample, "editedValue");
            if (expectedView.get(0).equals(replacement)) {
                throw Problem.bad("视图修改测试需要对首元素执行可观察的替换");
            }
            expectedView.set(0, replacement);
            if (!detached) {
                after.set(from, replacement);
            }
            if (!correctRead || !expectedView.equals(sequence(sample, "viewAfterEdit"))
                    || !after.equals(sequence(sample, "parentAfterEdit"))) {
                failures.add(reference + "：遍历或修改越过已登记的子列表边界");
            }
        }
        return conclude(failures, shapes.containsAll(Set.of("ADD", "REMOVE")),
                "缺少可确认的父列表插入和删除后的遍历、修改观察", "子列表在父列表插入及删除后符合调用契约");
    }

    static Verdict mapNulls(Map<String, Object> material) {
        if (!executed(material)) {
            return new Verdict("NOT_COVERED", "缺少目标 JDK 的 Map 写入实测");
        }
        String implementation = text(material, "implementation");
        text(material, "writePath");
        if (material.get("policyRef") == null) {
            return new Verdict("NOT_COVERED", "缺少调用方对空键和空值的处置约定");
        }
        text(material, "policyRef");
        Map<String, String> policy = Map.of("KEY", mapPolicy(material, "nullKeyOutcome"),
                "VALUE", mapPolicy(material, "nullValueOutcome"));
        boolean customComparator = false;
        if ("java.util.TreeMap".equals(implementation)) {
            if (material.get("comparator") == null) {
                return new Verdict("NOT_COVERED", "TreeMap 需要说明实际比较器");
            }
            customComparator = choice(material, "comparator", "NATURAL", "CUSTOM").equals("CUSTOM");
            if (customComparator) {
                text(material, "comparatorRef");
            }
        }
        var observed = new HashSet<String>();
        var failures = new ArrayList<String>();
        for (var sample : objects(material.get("samples"))) {
            String axis = choice(sample, "axis", "KEY", "VALUE");
            if (!observed.add(axis)) {
                throw Problem.bad("空键和空值测试各应提供一个隔离样本");
            }
            text(sample, "observationRef");
            if (!sample.containsKey("key") || !sample.containsKey("value")
                    || !(axis.equals("KEY") ? sample.get("key") == null && sample.get("value") instanceof String
                    : sample.get("value") == null && sample.get("key") instanceof String)) {
                throw Problem.bad("空键或空值样本需显式给出被测 null 与固定的非空对应值");
            }
            String raw = choice(sample, "directPut", "STORED", "THREW");
            String expectedPut = expectedDirectPut(implementation, customComparator, axis);
            if (expectedPut != null && !expectedPut.equals(raw)) {
                return new Verdict("NOT_COVERED", "直接 put 的观察与登记的标准 Map 实现不符：" + axis);
            }
            String outcome = choice(sample, "applicationOutcome", "STORED", "REJECTED", "FILTERED", "UNHANDLED_EXCEPTION");
            if (!outcome.equals(policy.get(axis))) {
                failures.add(axis + " 的应用实测为 " + outcome + "，契约要求 " + policy.get(axis));
            }
        }
        return conclude(failures, observed.containsAll(policy.keySet()), "缺少独立的 put(null, v) 或 put(k, null) 实测",
                "空键和空值的实际写入路径符合调用方契约");
    }

    static Verdict order(Map<String, Object> material) {
        if (!executed(material)) {
            return new Verdict("NOT_COVERED", "缺少目标 JDK 的集合遍历实测");
        }
        text(material, "implementation");
        text(material, "iterationPath");
        if (material.get("policyRef") == null) {
            return new Verdict("NOT_COVERED", "缺少调用方的排序或稳定性契约");
        }
        text(material, "policyRef");
        String policy = choice(material, "orderPolicy", "INSERTION", "SORTED", "STABLE_SORT", "REPEATABLE");
        boolean sorted = Set.of("SORTED", "STABLE_SORT").contains(policy);
        Map<String, Object> ranks = sorted ? object(material.get("sortRanks")) : Map.of();
        if (sorted) {
            text(material, "comparatorRef");
        }
        Set<String> items = null;
        var permutations = new HashMap<List<String>, List<List<String>>>();
        var references = new HashSet<String>();
        var failures = new ArrayList<String>();
        boolean ties = false;
        for (var sample : objects(material.get("samples"))) {
            String reference = text(sample, "observationRef");
            if (!references.add(reference)) {
                throw Problem.bad("集合遍历重复提交了同一次观察");
            }
            var input = ids(sample, "inputIds");
            var actual = ids(sample, "observedIds");
            var inputSet = Set.copyOf(input);
            if (!inputSet.equals(Set.copyOf(actual)) || items != null && !items.equals(inputSet)) {
                return new Verdict("NOT_COVERED", "遍历样本需要相同且可逐个对应的元素身份");
            }
            items = inputSet;
            var repeated = permutations.computeIfAbsent(input, unused -> new ArrayList<>());
            boolean conforms = switch (policy) {
                case "INSERTION" -> actual.equals(input);
                case "REPEATABLE" -> repeated.isEmpty() || actual.equals(repeated.get(0));
                case "SORTED" -> actual.equals(sorted(actual, ranks));
                default -> actual.equals(sorted(input, ranks));
            };
            repeated.add(actual);
            if (sorted) {
                ties |= input.stream().map(id -> rank(ranks, id)).distinct().count() < input.size();
            }
            if (!conforms) {
                failures.add(reference + " 的遍历 " + actual + " 不符合 " + policy + "，输入 " + input);
            }
        }
        boolean repeatedPermutations = permutations.size() >= 2
                && permutations.values().stream().allMatch(results -> results.size() >= 2);
        return conclude(failures, repeatedPermutations && (!policy.equals("STABLE_SORT") || ties),
                "需要相同元素的至少两种输入顺序，每种重复观察两次。稳定排序还需要等值元素",
                "重复遍历的实测结果符合登记的顺序或稳定性契约");
    }

    private static boolean executed(Map<String, Object> material) {
        for (String field : List.of("jobId", "artifact", "jdkVersion", "testCase", "scenario", "inputBoundary", "assertion")) {
            text(material, field);
        }
        return flag(material, "executed");
    }

    private static String mapPolicy(Map<String, Object> material, String field) {
        return choice(material, field, "STORED", "REJECTED", "FILTERED");
    }

    private static String expectedDirectPut(String implementation, boolean customComparator, String axis) {
        return switch (implementation) {
            case "java.util.HashMap" -> "STORED";
            case "java.util.Hashtable", "java.util.concurrent.ConcurrentHashMap" -> "THREW";
            case "java.util.TreeMap" -> axis.equals("VALUE") ? "STORED" : customComparator ? null : "THREW";
            default -> null;
        };
    }

    private static String choice(Map<String, Object> data, String key, String... choices) {
        String value = text(data, key);
        if (!List.of(choices).contains(value)) {
            throw Problem.bad("集合证据字段 " + key + " 有未登记的枚举值");
        }
        return value;
    }

    private static List<String> ids(Map<String, Object> sample, String key) {
        if (!(sample.get(key) instanceof List<?> values) || values.size() < 2 || values.size() > 100
                || values.stream().anyMatch(value -> !(value instanceof String id) || id.isBlank())
                || new HashSet<>(values).size() != values.size()) {
            throw Problem.bad("集合顺序证据需要至少两个不同的元素身份 " + key);
        }
        return values.stream().map(String.class::cast).toList();
    }

    private static List<String> sorted(List<String> values, Map<String, Object> ranks) {
        return values.stream().sorted(Comparator.comparingInt(id -> rank(ranks, id))).toList();
    }

    private static int rank(Map<String, Object> ranks, String id) {
        if (ranks.get(id) instanceof Integer number) {
            return number;
        }
        throw Problem.bad("集合排序证据缺少元素 " + id + " 的比较等级");
    }

    private static List<String> sequence(Map<String, Object> sample, String key) {
        if (!(sample.get(key) instanceof List<?> values)
                || values.stream().anyMatch(value -> !(value instanceof String))) {
            throw Problem.bad("集合证据字段需要有序的字符串列表 " + key);
        }
        return values.stream().map(String.class::cast).toList();
    }

    private static int index(Map<String, Object> sample, String key) {
        if (sample.get(key) instanceof Integer number && number >= 0) {
            return number;
        }
        throw Problem.bad("集合证据字段需要非负整数 " + key);
    }

    private static Verdict conclude(List<String> failures, boolean complete, String gap, String success) {
        if (!failures.isEmpty()) {
            return new Verdict("HIT", String.join("；", failures) + (complete ? "" : "。覆盖缺口：" + gap));
        }
        return complete ? new Verdict("PASS", success) : new Verdict("NOT_COVERED", gap);
    }
}
