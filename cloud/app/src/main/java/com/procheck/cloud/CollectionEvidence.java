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

    private static Verdict conclude(List<String> failures, boolean complete, String gap, String success) {
        if (!failures.isEmpty()) {
            return new Verdict("HIT", String.join("；", failures) + (complete ? "" : "。覆盖缺口：" + gap));
        }
        return complete ? new Verdict("PASS", success) : new Verdict("NOT_COVERED", gap);
    }
}
