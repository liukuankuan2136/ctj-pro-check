package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.map;
import static com.procheck.cloud.Values.objects;

/** 用发布评审和实际独立消费者记录核对二方库的依赖隔离。 */
final class LibraryDependencyCompatibilityEvidence {
    private LibraryDependencyCompatibilityEvidence() {}

    static Verdict assess(Map<String, Object> material) {
        coordinate(text(material, "library"));
        for (String key : List.of("releaseArtifactRef", "reviewRef", "apiSurfaceRef", "effectiveGraphRef", "consumerReportRef")) {
            text(material, key);
        }
        var violations = new LinkedHashSet<String>();
        var gaps = new LinkedHashSet<String>();
        var selectedBackends = new LinkedHashSet<String>();
        var selectedVersions = new LinkedHashSet<String>();

        var retained = strings(material, "approvedApiSymbols");
        var exposed = strings(material, "actualApiSymbols");
        if (flag(material, "apiReviewComplete")) {
            for (String symbol : exposed) {
                if (!retained.contains(symbol)) {
                    violations.add("公开 API 未证明需要对外提供 " + symbol);
                }
            }
        } else {
            gaps.add("缺少完整的公共 API 评审");
        }

        dependencies(material, violations, gaps);
        provenance(material, violations, gaps);
        consumers(material, selectedBackends, selectedVersions, violations, gaps);
        var facts = map("compatibilityObservations", List.copyOf(violations),
                "coverageGaps", List.copyOf(gaps), "verifiedBackendChoices", List.copyOf(selectedBackends),
                "verifiedDependencyChoices", List.copyOf(selectedVersions));
        if (!violations.isEmpty()) {
            return new Verdict("HIT", String.join("；", violations), false, facts);
        }
        return gaps.isEmpty() ? new Verdict("PASS", "发布物可追溯，独立消费者能够控制日志实现和依赖版本", false, facts)
                : new Verdict("NOT_COVERED", String.join("；", gaps), false, facts);
    }

    private static void dependencies(Map<String, Object> material, Set<String> violations, Set<String> gaps) {
        if (!flag(material, "effectiveGraphComplete")) {
            gaps.add("缺少完整的生效传递依赖图");
        }
        var seen = new LinkedHashSet<String>();
        for (var row : objects(material.get("dependencies"))) {
            String ga = coordinate(text(row, "coordinate"));
            text(row, "evidenceRef");
            String type = choice(row, "kind", "INTERNAL", "LOG_API", "LOG_BACKEND", "OTHER");
            String scope = choice(row, "scope", "compile", "runtime", "provided", "test", "packaged");
            if (!seen.add(ga)) {
                throw Problem.bad("有效依赖图重复登记 " + ga);
            }
            boolean exposed = flag(row, "availableToConsumerByDefault");
            if ("LOG_BACKEND".equals(type) && exposed) {
                violations.add("发布物会向消费者引入日志实现 " + ga);
            }
            if ("INTERNAL".equals(type) && !"provided".equals(scope) && exposed) {
                switch (choice(row, "scopeReview", "JUSTIFIED", "UNJUSTIFIED", "PENDING")) {
                    case "JUSTIFIED" -> text(row, "scopeDecisionRef");
                    case "UNJUSTIFIED" -> violations.add("二方依赖直接进入消费者且没有合理范围 " + ga);
                    default -> gaps.add("二方依赖范围尚未评审 " + ga);
                }
            }
        }
    }

    private static void provenance(Map<String, Object> material, Set<String> violations, Set<String> gaps) {
        for (var field : List.of("maintainer", "sourceRepository", "releaseChanges")) {
            var row = Values.object(material.get(field));
            text(row, "verificationRef");
            switch (choice(row, "status", "VERIFIED", "NOT_FOUND", "UNVERIFIED")) {
                case "VERIFIED" -> text(row, "valueRef");
                case "NOT_FOUND" -> violations.add("检索后仍无法追溯 " + provenanceLabel(field));
                default -> gaps.add("尚未验证 " + provenanceLabel(field));
            }
        }
    }

    private static String provenanceLabel(String field) {
        return switch (field) {
            case "maintainer" -> "维护者";
            case "sourceRepository" -> "源码位置";
            default -> "发布变更记录";
        };
    }

    private static void consumers(Map<String, Object> material, Set<String> backends, Set<String> versions,
                                  Set<String> violations, Set<String> gaps) {
        var cases = new LinkedHashSet<String>();
        String expectedArtifact = digest(material, "releaseArtifactSha256");
        for (var sample : objects(material.get("consumerCases"))) {
            String name = text(sample, "consumerCase");
            if (!cases.add(name)) {
                throw Problem.bad("消费者场景重复 " + name);
            }
            text(sample, "executionRef");
            if (!flag(sample, "isolated") || !expectedArtifact.equals(digest(sample, "loadedLibrarySha256"))) {
                gaps.add("消费者未在隔离环境加载登记制品 " + name);
                continue;
            }
            String expectedBackend = text(sample, "requestedBackend");
            String expectedVersion = text(sample, "requestedInternalVersion");
            if (!flag(sample, "runtimeTraceComplete")) {
                gaps.add("缺少实际日志和依赖来源记录 " + name);
                continue;
            }
            if (!Set.of(expectedBackend).equals(strings(sample, "loadedBackends"))) {
                violations.add("消费者 " + name + " 加载了额外日志实现或未使用选定实现");
            } else {
                backends.add(expectedBackend);
            }
            if (!expectedVersion.equals(text(sample, "loadedInternalVersion"))) {
                violations.add("消费者 " + name + " 无法选择所声明的二方依赖版本");
            } else {
                versions.add(expectedVersion);
            }
            if (!flag(sample, "publicBehaviorPreserved")) {
                violations.add("消费者 " + name + " 在保持同一库制品时观察到公开行为改变");
            }
        }
        if (backends.size() < 2 || versions.size() < 2) {
            gaps.add("需要两种独立日志实现和两种依赖版本的消费者对照");
        }
    }

    private static Set<String> strings(Map<String, Object> data, String key) {
        if (!(data.get(key) instanceof List<?> values)) {
            throw Problem.bad("证据清单缺失 " + key);
        }
        var result = new LinkedHashSet<String>();
        for (Object value : values) {
            if (!(value instanceof String item) || item.isBlank() || item.length() > 512 || !result.add(item)) {
                throw Problem.bad("证据清单含无效或重复的条目 " + key);
            }
        }
        return result;
    }

    private static String digest(Map<String, Object> data, String key) {
        String value = text(data, key);
        if (!value.matches("[0-9a-f]{64}")) {
            throw Problem.bad("制品需要 SHA-256 摘要 " + key);
        }
        return value;
    }

    private static String coordinate(String value) {
        if (!value.matches("[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+")) {
            throw Problem.bad("无效二方库坐标 " + value);
        }
        return value;
    }

    private static String choice(Map<String, Object> data, String key, String... choices) {
        String selected = text(data, key);
        if (!List.of(choices).contains(selected)) {
            throw Problem.bad("无效的发布兼容评审字段 " + key);
        }
        return selected;
    }
}
