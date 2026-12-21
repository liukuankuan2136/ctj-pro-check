package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;
import com.procheck.engine.MavenReactorScope;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.map;
import static com.procheck.cloud.Values.object;
import static com.procheck.cloud.Values.objects;

/** 用同一构建组合的有效依赖和授权选型记录评审平台引入的新实现。 */
final class PlatformDependencyEvidence {
    private static final Set<String> RUNTIME = Set.of("compile", "runtime", "bundled", "system");
    private static final Map<String, String> DIMENSIONS = Map.of(
            "performance", "性能", "maintenance", "维护", "compatibility", "兼容性", "license", "许可证");

    private PlatformDependencyEvidence() {}

    static Verdict assess(Map<String, Object> material) {
        String pom = text(material, "platformPom");
        if (!MavenReactorScope.pomPath(pom) || !Rules.relativePath(pom)) {
            throw Problem.bad("评审需绑定仓库中的平台 POM");
        }
        choice(material, "platformKind", "FOUNDATION", "CORE_DATA", "NEAR_HARDWARE");
        text(material, "platformRegistryRef");
        text(material, "collectionRef");
        List<String> profiles;
        try {
            profiles = MavenReactorScope.profiles(text(material, "buildTarget"));
        } catch (IllegalArgumentException e) {
            throw Problem.bad(e.getMessage());
        }
        var before = model(object(material.get("baseline")), profiles);
        var current = model(object(material.get("current")), profiles);
        var reviews = new LinkedHashMap<Artifact, Map<String, Object>>();
        for (var row : objects(material.get("assessments"))) {
            var artifact = artifact(row);
            if (reviews.putIfAbsent(artifact, row) != null) {
                throw Problem.bad("同一实现和版本重复评审 " + artifact.identity().coordinate());
            }
        }
        var violations = new LinkedHashSet<String>();
        var gaps = new LinkedHashSet<String>();
        var introduced = new ArrayList<Map<String, String>>();
        if (!before.complete() || !current.complete()) {
            gaps.add("缺少基准或当前提交的完整有效依赖图");
        }
        for (var use : before.complete() ? current.runtime().values() : List.<Use>of()) {
            String coordinate = use.artifact().identity().coordinate();
            if ("INTERNAL".equals(use.origin()) || "API".equals(use.kind())) {
                continue;
            }
            if ("UNKNOWN".equals(use.origin()) || "UNKNOWN".equals(use.kind())) {
                gaps.add(coordinate + " 的归属或实现类型待确认");
                continue;
            }
            var old = before.runtime().get(use.artifact().identity());
            if (old != null && "THIRD_PARTY".equals(old.origin()) && "IMPLEMENTATION".equals(old.kind())) {
                continue;
            }
            if (old != null && ("UNKNOWN".equals(old.origin()) || "UNKNOWN".equals(old.kind()))) {
                gaps.add(coordinate + " 的基准归属或实现类型待确认");
                continue;
            }
            introduced.add(Map.of("coordinate", coordinate, "version", use.artifact().version(),
                    "scope", use.scope(), "evidenceRef", use.evidenceRef()));
            var review = reviews.get(use.artifact());
            if (review == null) {
                gaps.add(coordinate + " 缺少对应有效版本的选型评审");
                continue;
            }
            review(coordinate, review, violations, gaps);
        }
        var facts = map("subjectPath", pom, "platformKind", material.get("platformKind"),
                "baselineComplete", before.complete(), "newViolation", !violations.isEmpty(),
                "introducedImplementations", introduced, "reviewGaps", List.copyOf(gaps));
        if (!violations.isEmpty()) {
            return new Verdict("HIT", summarize(violations), false, facts);
        }
        if (!gaps.isEmpty()) {
            return new Verdict("NOT_COVERED", summarize(gaps), false, facts);
        }
        return new Verdict("PASS", introduced.isEmpty() ? "当前构建组合未引入新的第三方实现"
                : "新引入的第三方实现已核对选型、影响、备选方案和退出路径", false, facts);
    }

    private record Identity(String coordinate, String type, String classifier) {}
    private record Artifact(Identity identity, String version) {}
    private record Use(Artifact artifact, String origin, String kind, String scope, String evidenceRef) {}
    private record Model(boolean complete, Map<Identity, Use> runtime) {}

    private static Model model(Map<String, Object> material, List<String> profiles) {
        text(material, "effectiveGraphRef");
        text(material, "activationRef");
        if (!(material.get("activeProfileIds") instanceof List<?> ids) || !profiles.equals(ids)) {
            throw Problem.bad("有效依赖图的 profile 与登记构建目标不一致");
        }
        boolean complete = flag(material, "complete");
        var selected = new LinkedHashMap<Identity, Use>();
        for (var row : objects(material.get("dependencies"))) {
            var artifact = artifact(row);
            String scope = choice(row, "scope", "compile", "runtime", "bundled", "provided", "test", "system");
            String origin = choice(row, "origin", "INTERNAL", "THIRD_PARTY", "UNKNOWN");
            String kind = choice(row, "kind", "API", "IMPLEMENTATION", "UNKNOWN");
            String reference = text(row, "evidenceRef");
            text(row, "classificationRef");
            if (RUNTIME.contains(scope) && selected.putIfAbsent(artifact.identity(),
                    new Use(artifact, origin, kind, scope, reference)) != null) {
                throw Problem.bad("有效依赖图对同一制品记录了多个运行时版本 " + artifact.identity().coordinate());
            }
        }
        return new Model(complete, selected);
    }

    private static Artifact artifact(Map<String, Object> row) {
        String coordinate = text(row, "coordinate");
        String type = text(row, "type");
        String classifier = row.get("classifier") instanceof String value ? value : "";
        String version = text(row, "version");
        if (!coordinate.matches("[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+") || !type.matches("[A-Za-z0-9_.-]+")
                || !classifier.matches("[A-Za-z0-9_.-]*") || version.contains("${") || version.startsWith("[")
                || version.startsWith("(") || Set.of("LATEST", "RELEASE").contains(version)) {
            throw Problem.bad("需要有效坐标和已解析版本 " + coordinate);
        }
        return new Artifact(new Identity(coordinate, type, classifier), version);
    }

    private static void review(String coordinate, Map<String, Object> review, Set<String> violations, Set<String> gaps) {
        text(review, "reviewRef");
        for (var item : List.of("selection", "alternative", "exitPlan")) {
            String label = switch (item) {
                case "selection" -> "选型依据";
                case "alternative" -> "备选方案";
                default -> "退出方案";
            };
            conclusion(coordinate, label, review.get(item), violations, gaps);
        }
        var impact = review.get("impact") == null ? Map.<String, Object>of() : object(review.get("impact"));
        for (var key : List.of("performance", "maintenance", "compatibility", "license")) {
            conclusion(coordinate, DIMENSIONS.get(key), impact.get(key), violations, gaps);
        }
        String stress = choice(review, "benchmarkNeed", "REQUIRED", "NOT_REQUIRED", "PENDING");
        if ("PENDING".equals(stress)) {
            gaps.add(coordinate + " 的压测适用性待确认");
        } else if ("REQUIRED".equals(stress)) {
            benchmark(coordinate, review.get("benchmark"), violations, gaps);
        } else if (review.get("benchmarkDecisionRef") != null) {
            text(review, "benchmarkDecisionRef");
        } else {
            gaps.add(coordinate + " 缺少无需压测的决定依据");
        }
    }

    private static void conclusion(String coordinate, String label, Object input, Set<String> violations, Set<String> gaps) {
        if (input == null) {
            gaps.add(coordinate + " 缺少" + label + "材料");
            return;
        }
        var result = object(input);
        switch (choice(result, "status", "ACCEPTED", "REJECTED", "PENDING")) {
            case "ACCEPTED" -> text(result, "evidenceRef");
            case "REJECTED" -> {
                text(result, "evidenceRef");
                violations.add(coordinate + " 的" + label + "未通过评审");
            }
            default -> gaps.add(coordinate + " 的" + label + "待评审");
        }
    }

    private static void benchmark(String coordinate, Object raw, Set<String> violations, Set<String> gaps) {
        if (raw == null) {
            gaps.add(coordinate + " 缺少已要求的代表性压测");
            return;
        }
        var sample = object(raw);
        text(sample, "workloadRef");
        text(sample, "budgetRef");
        text(sample, "testRef");
        if (!flag(sample, "representative") || !flag(sample, "sameConditions")) {
            gaps.add(coordinate + " 的压测条件无法对照");
            return;
        }
        var metrics = new LinkedHashSet<String>();
        for (var metric : objects(sample.get("metrics"))) {
            String name = text(metric, "name");
            text(metric, "unit");
            if (!metrics.add(name)) {
                throw Problem.bad("压测指标重复 " + name);
            }
            decimal(metric, "baseline");
            if (decimal(metric, "current").compareTo(decimal(metric, "maximum")) > 0) {
                violations.add(coordinate + " 的实测指标 " + name + " 超出登记预算");
            }
        }
        if (metrics.isEmpty()) {
            gaps.add(coordinate + " 缺少压测指标");
        }
    }

    private static BigDecimal decimal(Map<String, Object> data, String key) {
        if (!(data.get(key) instanceof Number number)) {
            throw Problem.bad("压测指标需要非负数 " + key);
        }
        try {
            var value = new BigDecimal(number.toString());
            if (value.signum() >= 0) {
                return value;
            }
        } catch (NumberFormatException ignored) {
            // 不接受无法比较的值。
        }
        throw Problem.bad("压测指标需要有限非负数 " + key);
    }

    private static String choice(Map<String, Object> data, String key, String... allowed) {
        String value = text(data, key);
        if (!List.of(allowed).contains(value)) {
            throw Problem.bad("无效的选型评审字段 " + key);
        }
        return value;
    }

    private static String summarize(Set<String> messages) {
        return String.join("；", messages.stream().limit(12).toList());
    }
}
