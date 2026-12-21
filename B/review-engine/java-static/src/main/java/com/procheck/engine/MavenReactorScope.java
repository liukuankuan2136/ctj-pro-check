package com.procheck.engine;

import java.util.List;
import java.util.Comparator;
import java.util.LinkedHashSet;
import java.util.TreeMap;
import java.util.stream.Collectors;

/** 同一个审查目标只比较一组已激活的 Maven profile。 */
public final class MavenReactorScope {
    public static final String HIT_PREFIX = "maven-reactor-versions:";
    private static final String PREFIX = "profiles:";

    private MavenReactorScope() {}

    public static List<String> profiles(String target) {
        if (target == null || !target.startsWith(PREFIX) || target.length() > 1024) {
            throw new IllegalArgumentException("构建目标应为 profiles: 加按字典序排列的 profile ID");
        }
        String ids = target.substring(PREFIX.length());
        var profiles = ids.isEmpty() ? List.<String>of() : List.of(ids.split(",", -1));
        if (!profiles.stream().allMatch(id -> id.matches("[A-Za-z0-9_.-]+"))
                || !profiles.equals(profiles.stream().distinct().sorted().toList())) {
            throw new IllegalArgumentException("构建目标的 profile ID 必须有效、唯一并按字典序排列");
        }
        return profiles;
    }

    public static boolean pomPath(String path) {
        return path != null && (path.equals("pom.xml") || path.endsWith("/pom.xml"));
    }

    public record Dependency(String module, String coordinate, String version) {}
    public record Conflict(String coordinate, String firstModule, String secondModule) {}

    public static List<Conflict> conflicts(List<Dependency> dependencies) {
        var groups = dependencies.stream().distinct().collect(Collectors.groupingBy(Dependency::coordinate,
                TreeMap::new, Collectors.toList()));
        var conflicts = new LinkedHashSet<Conflict>();
        groups.forEach((coordinate, uses) -> {
            uses.sort(Comparator.comparing(Dependency::module));
            for (int left = 0; left < uses.size(); left++) {
                var first = uses.get(left);
                for (int right = left + 1; right < uses.size(); right++) {
                    var second = uses.get(right);
                    if (!first.module().equals(second.module()) && !first.version().equals(second.version())) {
                        conflicts.add(new Conflict(coordinate, first.module(), second.module()));
                    }
                }
            }
        });
        return List.copyOf(conflicts);
    }
}
