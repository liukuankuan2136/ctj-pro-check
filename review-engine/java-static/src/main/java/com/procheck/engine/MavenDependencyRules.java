package com.procheck.engine;

import com.procheck.engine.PomDetector.Coordinate;
import com.procheck.engine.PomDetector.Document;
import com.procheck.engine.PomDetector.Section;
import com.procheck.engine.PomDetector.Value;
import com.procheck.engine.Review.Detector;
import com.procheck.engine.Review.Evidence;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.procheck.engine.Review.Output;
import com.procheck.engine.Review.Result;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

final class MavenDependencyRules {
    private MavenDependencyRules() {}

    private record Pom(String revision, String path, String text, Document document) {
        Evidence evidence(Xml.Node node, String symbol) {
            return Review.evidence(revision, path, text, node.line, node.end, symbol);
        }
    }

    private static final class Check {
        final List<Hit> hits = new ArrayList<>();
        final Set<String> gaps = new LinkedHashSet<>();
        boolean applicable;
    }

    private abstract static class PomRule implements Detector {
        @Override public Result scan(Input input) {
            var output = new Output();
            for (String path : input.paths()) {
                if (!path.equals("pom.xml") && !path.endsWith("/pom.xml")) {
                    continue;
                }
                try {
                    Check before = read(input, input.git().base(), input.previousPath(path));
                    Check after = read(input, input.git().head(), path);
                    var gaps = new LinkedHashSet<>(before.gaps);
                    gaps.addAll(after.gaps);
                    if (before.applicable || after.applicable || input.followUpPaths().contains(path)) {
                        output.compare(path, before.hits, after.hits);
                    } else if (gaps.isEmpty()) {
                        output.mark(path, "NOT_TRIGGERED", "POM 没有落入本规则的依赖声明");
                    }
                    if (!gaps.isEmpty()) {
                        output.mark(path, "NOT_COVERED", String.join("。", gaps));
                    }
                } catch (RuntimeException e) {
                    output.mark(path, "ERROR", Objects.toString(e.getMessage(), "POM 分析失败"));
                }
            }
            return output.result();
        }

        private Check read(Input input, String revision, String path) {
            var result = new Check();
            input.git().read(revision, path).ifPresent(text -> {
                var pom = new Pom(revision, path, text, PomDetector.parse(text));
                if (pom.document().unnamedProfile()) {
                    result.gaps.add("无法定位缺少固定 ID 的 Maven profile");
                }
                inspect(input, pom, result);
            });
            return result;
        }

        abstract void inspect(Input input, Pom pom, Check result);
    }

    static final class FamilyVersions extends PomRule {
        @Override public String id() { return "maven.family-version-source"; }

        private record Use(Coordinate coordinate, Xml.Node declaration, Value version, Set<Xml.Node> properties,
                           boolean managed) {}
        private record Family(String name, List<Use> uses) {}

        @Override void inspect(Input input, Pom pom, Check result) {
            var families = (Map<?, ?>) input.parameters().get("libraryGroups");
            var approved = (List<?>) input.parameters().getOrDefault("approvedManagementPoms", List.of());
            Set<Family> assessed = new HashSet<>();
            for (Section section : pom.document().sections()) {
                var uses = dependencies(pom, section, result);
                for (var family : families.entrySet()) {
                    var members = (List<?>) family.getValue();
                    var selected = uses.stream().filter(use -> members.contains(use.coordinate().ga())).toList();
                    if (selected.stream().map(use -> use.coordinate().ga()).distinct().count() < 2) {
                        continue;
                    }
                    result.applicable = true;
                    String name = family.getKey().toString();
                    if (!assessed.add(new Family(name, selected))) {
                        continue;
                    }
                    inspectFamily(pom, section, result, name, selected, approved.contains(pom.path()));
                }
            }
        }

        private List<Use> dependencies(Pom pom, Section section, Check result) {
            var managed = new LinkedHashMap<Coordinate, Xml.Node>();
            for (Xml.Node node : section.management()) {
                var coordinate = PomDetector.coordinate(node, section.properties());
                if (known(coordinate)) {
                    managed.put(coordinate, node);
                }
            }
            var declarations = new ArrayList<>(PomDetector.direct(pom.document().root()));
            if (section.profile() != null) {
                declarations.addAll(PomDetector.direct(section.element()));
            }
            var uses = new LinkedHashMap<Coordinate, Use>();
            for (Xml.Node node : declarations) {
                var coordinate = PomDetector.coordinate(node, section.properties());
                if (!known(coordinate)) {
                    result.gaps.add("依赖坐标未解析，无法确定所属库群");
                    continue;
                }
                Xml.Node manager = managed.get(coordinate);
                var version = PomDetector.field(node, manager, "version", section.properties(), null,
                        "本 POM 无法确认版本来源，可能来自父 POM 或 BOM");
                Set<Xml.Node> properties = new HashSet<>(version.origins());
                properties.retainAll(section.properties().values());
                uses.put(coordinate, new Use(coordinate, node, version, properties,
                        manager != null && node.value("version") == null && manager.value("version") != null));
            }
            return List.copyOf(uses.values());
        }

        private void inspectFamily(Pom pom, Section section, Check result, String name,
                                   List<Use> selected, boolean approvedManagement) {
            if (selected.stream().anyMatch(use -> use.version().value() == null)) {
                result.gaps.add("库群 " + name + " 的版本来源未完整解析");
                return;
            }
            boolean uniform = selected.stream().map(use -> use.version().value()).distinct().count() == 1;
            var sharedProperties = new HashSet<>(selected.get(0).properties());
            selected.forEach(use -> sharedProperties.retainAll(use.properties()));
            if (uniform && (!sharedProperties.isEmpty() || approvedManagement && selected.stream().allMatch(Use::managed))) {
                return;
            }
            String symbol = scope(section) + ":" + name;
            var references = new LinkedHashSet<Evidence>();
            var versions = new ArrayList<String>();
            for (Use use : selected) {
                references.add(pom.evidence(use.declaration(), symbol));
                for (Xml.Node origin : use.version().origins()) {
                    references.add(pom.evidence(origin, symbol));
                }
                versions.add(use.coordinate().ga() + "=" + use.version().value() + "（" + use.version().basis() + "）");
            }
            var locations = List.copyOf(references);
            result.hits.add(new Hit("library-family:" + symbol, "库群依赖未使用统一的版本来源",
                    name + "（" + scope(section) + "）：" + String.join("、", versions),
                    "让库群成员引用同一个版本属性，或统一由已批准的 POM 管理。", locations, locations,
                    null, null, Map.of("libraryGroup", name, "profile", scope(section))));
        }
    }

    static final class DeclarationPlacement extends PomRule {
        @Override public String id() { return "maven.dependency-placement"; }

        @Override void inspect(Input input, Pom pom, Check result) {
            for (Section section : pom.document().sections()) {
                inspectDirect(pom, section, result);
            }
            var expected = (Map<?, ?>) input.parameters().getOrDefault("expectedDirectDependencies", Map.of());
            if (expected.get(pom.path()) instanceof List<?> coordinates) {
                result.applicable = true;
                inspectExpected(pom, coordinates, result);
            }
        }

        private void inspectDirect(Pom pom, Section section, Check result) {
            for (Xml.Node node : PomDetector.direct(section.element())) {
                result.applicable = true;
                var coordinate = PomDetector.coordinate(node, section.properties());
                if (!known(coordinate)) {
                    result.gaps.add("依赖坐标未解析，无法定位声明");
                    continue;
                }
                String symbol = scope(section) + ":" + coordinate.ga() + ":" + coordinate.type() + ":" + coordinate.classifier();
                String dependencyScope = PomDetector.field(node, null, "scope", section.properties(), null, null).value();
                if ("pom".equals(coordinate.type()) && "import".equals(dependencyScope)) {
                    add(result, pom, node, symbol, "bom-location", "BOM 导入位于直接依赖", "将 BOM 导入放入 dependencyManagement。");
                    continue;
                }
                var version = node.child("version");
                var scope = node.child("scope");
                boolean childScope = pom.document().root().child("parent").isPresent() && scope.isPresent();
                if (version.isPresent() || childScope) {
                    Xml.Node location = version.orElseGet(scope::orElseThrow);
                    String title = version.isPresent() ? "直接依赖声明了仲裁版本" : "子项目直接依赖指定了 scope";
                    add(result, pom, location, symbol, "direct-management", title,
                            "在 dependencyManagement 管理版本和作用域，dependencies 保留直接依赖。");
                }
            }
        }

        private void inspectExpected(Pom pom, List<?> coordinates, Check result) {
            Section root = pom.document().sections().get(0);
            var direct = new HashSet<String>();
            boolean unknown = false;
            for (Xml.Node node : PomDetector.direct(root.element())) {
                var coordinate = PomDetector.coordinate(node, root.properties());
                if (known(coordinate)) {
                    direct.add(coordinate.ga());
                } else {
                    unknown = true;
                }
            }
            var checked = new HashSet<String>();
            for (Xml.Node node : root.management()) {
                var coordinate = PomDetector.coordinate(node, root.properties());
                String scope = PomDetector.field(node, null, "scope", root.properties(), null, null).value();
                if (!known(coordinate) || "pom".equals(coordinate.type()) && "import".equals(scope)) {
                    continue;
                }
                String ga = coordinate.ga();
                if (!coordinates.contains(ga) || direct.contains(ga) || !checked.add(ga)) {
                    continue;
                }
                if (!unknown) {
                    add(result, pom, node, "project:" + ga, "management-only", "登记的直接依赖仅存在于版本管理",
                            "保留管理项，并在 dependencies 显式声明此依赖。");
                }
            }
            for (Object ga : coordinates) {
                if (!direct.contains(ga) && (unknown || !checked.contains(ga))) {
                    result.gaps.add("无法从本 POM 定位部分登记的直接依赖或其管理项");
                    return;
                }
            }
        }

        private void add(Check result, Pom pom, Xml.Node node, String symbol, String kind, String title, String advice) {
            result.hits.add(new Hit(kind + ":" + symbol, title, symbol, advice, pom.evidence(node, symbol)));
        }
    }

    private static boolean known(Coordinate coordinate) {
        return coordinate.group() != null && !coordinate.group().isBlank() && coordinate.artifact() != null
                && !coordinate.artifact().isBlank() && coordinate.type() != null && coordinate.classifier() != null;
    }

    private static String scope(Section section) {
        return section.profile() == null ? "project" : "profile:" + section.profile();
    }
}
