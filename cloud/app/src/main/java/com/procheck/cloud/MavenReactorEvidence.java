package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;
import com.procheck.engine.MavenReactorScope;
import com.procheck.engine.MavenReactorScope.Dependency;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.map;
import static com.procheck.cloud.Values.objects;

/** 从两侧实际 Maven 有效模型推导同一激活组合的跨模块版本冲突。 */
final class MavenReactorEvidence {
    private MavenReactorEvidence() {}

    static Verdict assess(Map<String, Object> material) {
        text(material, "jobId");
        text(material, "mavenVersion");
        String reactor = pomPath(text(material, "reactorPom"));
        List<String> profiles;
        try {
            profiles = MavenReactorScope.profiles(text(material, "buildTarget"));
        } catch (IllegalArgumentException e) {
            throw Problem.bad(e.getMessage());
        }
        var before = model(Values.object(material.get("baseline")), reactor, profiles);
        var current = model(Values.object(material.get("current")), reactor, profiles);
        var previousConflicts = MavenReactorScope.conflicts(before.dependencies());
        var conflicts = MavenReactorScope.conflicts(current.dependencies());
        var coordinates = conflicts.stream().map(MavenReactorScope.Conflict::coordinate).distinct().toList();
        var witnesses = current.uses().stream().filter(use -> conflicts.stream().anyMatch(conflict ->
                conflict.coordinate().equals(use.dependency().coordinate()) && (conflict.firstModule().equals(use.dependency().module())
                        || conflict.secondModule().equals(use.dependency().module())))).limit(32).map(Use::dto).toList();
        var facts = map("subjectPath", reactor, "baselinePaths", before.paths(), "currentPaths", current.paths(),
                "modelComplete", current.complete(), "baselineComplete", before.complete(),
                "newViolation", before.complete() && !previousConflicts.containsAll(conflicts),
                "effectiveCoordinates", coordinates, "effectiveConflictCount", conflicts.size(),
                "modelIdentity", Runs.hash(before.identity() + "\n" + current.identity()), "effectiveDependencies", witnesses);
        if (!conflicts.isEmpty()) {
            return new Verdict("HIT", "有效模型中的跨模块依赖版本冲突 " + coordinates.stream().limit(12).toList(), false, facts);
        }
        return current.complete()
                ? new Verdict("PASS", "同一激活组合的实际 reactor 中未发现跨模块直接依赖版本冲突", false, facts)
                : new Verdict("NOT_COVERED", "缺少完整 reactor 清单、有效直接依赖及 profile 激活组合", false, facts);
    }

    private record Use(Dependency dependency, String declarationRef) {
        Map<String, String> dto() {
            return Map.of("modulePom", dependency.module(), "coordinate", dependency.coordinate(),
                    "version", dependency.version(), "declarationRef", declarationRef);
        }
    }

    private record Model(List<String> paths, List<Use> uses, boolean complete) {
        List<Dependency> dependencies() { return uses.stream().map(Use::dependency).toList(); }

        String identity() {
            var ordered = dependencies().stream().sorted(Comparator.comparing(Dependency::module)
                    .thenComparing(Dependency::coordinate).thenComparing(Dependency::version)).toList();
            return complete + "|" + paths.stream().sorted().toList() + "|" + ordered;
        }
    }

    private static Model model(Map<String, Object> data, String reactor, List<String> profiles) {
        text(data, "effectiveModelRef");
        text(data, "activationRef");
        boolean complete = flag(data, "reactorComplete") && flag(data, "dependenciesComplete");
        var declaredActive = items(data.get("activeProfileIds"));
        // 报告与发布绑定使用同一激活组合，基准和待审各自确认。
        if (!declaredActive.equals(Set.copyOf(profiles))) {
            throw Problem.bad("实际激活 profile 与构建目标不一致");
        }
        var paths = new LinkedHashSet<String>();
        var uses = new ArrayList<Use>();
        var observed = new HashSet<String>();
        for (var module : objects(data.get("modules"))) {
            String path = pomPath(text(module, "pomPath"));
            if (!paths.add(path)) {
                throw Problem.bad("有效 reactor 含重复模块 " + path);
            }
            var moduleProfiles = items(module.get("activeProfileIds"));
            if (!declaredActive.containsAll(moduleProfiles)) {
                throw Problem.bad("模块 profile 超出登记的激活组合 " + path);
            }
            observed.addAll(moduleProfiles);
            var entries = new HashSet<List<String>>();
            for (var row : objects(module.get("directDependencies"))) {
                String coordinate = text(row, "coordinate");
                String version = text(row, "version");
                String type = text(row, "type");
                String classifier = row.get("classifier") instanceof String s ? s : "";
                String reference = text(row, "declarationRef");
                if (!coordinate.matches("[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+") || !type.matches("[A-Za-z0-9_.-]+")
                        || !classifier.matches("[A-Za-z0-9_.-]*") || version.contains("${") || version.startsWith("[")
                        || version.startsWith("(") || Set.of("LATEST", "RELEASE").contains(version)) {
                    throw Problem.bad("有效模型包含未解析的直接依赖 " + coordinate);
                }
                if (!entries.add(List.of(coordinate, type, classifier))) {
                    throw Problem.bad("有效模块模型中重复登记直接依赖 " + coordinate);
                }
                if (!reactor.equals(path)) {
                    uses.add(new Use(new Dependency(path, coordinate, version), reference));
                }
            }
        }
        return new Model(List.copyOf(paths), uses, complete && paths.contains(reactor) && observed.equals(declaredActive));
    }

    private static Set<String> items(Object raw) {
        if (!(raw instanceof List<?> values)) {
            throw Problem.bad("需要实际激活 profile 列表");
        }
        var ids = new HashSet<String>();
        for (var value : values) {
            if (!(value instanceof String id) || !id.matches("[A-Za-z0-9_.-]+") || !ids.add(id)) {
                throw Problem.bad("实际激活 profile 含无效或重复的 ID");
            }
        }
        return ids;
    }

    private static String pomPath(String path) {
        if (!Rules.relativePath(path) || !MavenReactorScope.pomPath(path)) {
            throw Problem.bad("有效模型需要仓库内的 pom.xml 路径");
        }
        return path;
    }
}
