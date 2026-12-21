package com.procheck.engine;

import com.procheck.engine.MavenReactorScope.Conflict;
import com.procheck.engine.MavenReactorScope.Dependency;
import com.procheck.engine.PomDetector.Coordinate;
import com.procheck.engine.Review.Detector;
import com.procheck.engine.Review.Evidence;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.procheck.engine.Review.Output;
import com.procheck.engine.Review.Result;
import com.procheck.engine.Review.Snapshot;

import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/** 通过固定 Git 对象比较一个 Maven reactor 内子项目的直接依赖。 */
final class MavenReactorVersions implements Detector {
    private static final int MAX_POMS = 256;

    @Override public String id() { return "maven.reactor-direct-versions"; }

    @Override public Result scan(Input input) {
        String subject = (String) input.parameters().get("evidenceSubject");
        String target = (String) input.parameters().get("evidenceTarget");
        var out = new Output();
        if (!MavenReactorScope.pomPath(subject) || !input.owns(subject)) {
            out.mark(subject, "NOT_COVERED", "已登记的 reactor POM 不在当前绑定模块内");
            return out.result();
        }
        var profiles = MavenReactorScope.profiles(target);
        if (!input.followUpPaths().contains(subject) && input.git().changes().stream().noneMatch(change ->
                relevantName(change.path()) || relevantName(change.oldPath()))) {
            return out.result();
        }
        try {
            var before = new Reactor(input.git(), input.git().base(), profiles, input.previousPath(subject));
            var current = new Reactor(input.git(), input.git().head(), profiles, subject);
            if (!input.followUpPaths().contains(subject) && input.git().changes().stream().noneMatch(change ->
                    before.touches(change.oldPath()) || current.touches(change.path()))) {
                return out.result();
            }
            out.summaries.put("effectiveModelScope", List.of(Map.of("baselineRequiredPaths", before.existingMembers(),
                    "currentRequiredPaths", current.existingMembers())));
            var conflicts = current.conflicts();
            if (!conflicts.isEmpty()) {
                var hit = current.hit(target, conflicts);
                out.raw.add(hit);
                boolean newConflict = before.complete() && !before.conflicts().containsAll(conflicts);
                if (newConflict) {
                    out.added.add(hit);
                }
                out.mark(subject, "HIT", "同一激活组合中发现跨子项目的直接依赖版本冲突");
                if (!before.complete()) {
                    out.mark(subject, "NOT_COVERED", "基准模型不完整，存量与新增冲突待有效模型核对", "sourceBaseline");
                }
            } else if (current.complete()) {
                out.mark(subject, "PASS", "已比较同一激活组合内的直接依赖版本");
            }
            if (!current.complete()) {
                out.mark(subject, "NOT_COVERED", String.join("；", current.gaps.stream().limit(8).toList()));
            }
        } catch (IllegalArgumentException e) {
            out.mark(subject, "ERROR", Objects.toString(e.getMessage(), "Maven reactor 分析失败"));
        }
        return out.result();
    }

    private static boolean relevantName(String path) {
        return MavenReactorScope.pomPath(path) || path != null && (path.contains("/.mvn/") || path.startsWith(".mvn/"));
    }

    private record Pom(String path, String text, PomDetector.Document document) {}
    private record Declaration(Pom pom, Xml.Node node, Declaration inheritedVersion) {
        Declaration versionDeclaration() { return inheritedVersion == null ? this : inheritedVersion; }
    }
    private record Model(Pom pom, Map<String, Xml.Node> properties, Map<Coordinate, Declaration> managed,
                         Map<Coordinate, Declaration> direct, List<Xml.Node> sections, boolean determinate) {}
    private record Use(Dependency dependency, Declaration declaration, Declaration manager) {}

    private static final class Reactor {
        private final Snapshot git;
        private final String revision;
        private final List<String> profiles;
        private final String root;
        private final Set<String> paths;
        private final Set<String> gaps = new LinkedHashSet<>();
        private final Set<String> loaded = new LinkedHashSet<>();
        private final Set<String> activeFound = new LinkedHashSet<>();
        private final Set<String> ambiguous = new LinkedHashSet<>();
        private final Set<String> outstanding = new LinkedHashSet<>();
        private final Set<String> members = new LinkedHashSet<>();
        private final Map<String, Model> models = new HashMap<>();
        private final List<Use> uses = new ArrayList<>();
        private boolean buildOverrides;

        Reactor(Snapshot git, String revision, List<String> profiles, String root) {
            this.git = git;
            this.revision = revision;
            this.profiles = profiles;
            this.root = root;
            this.paths = new LinkedHashSet<>(git.paths(revision));
            loaded.add(root);
            if (!paths.contains(root)) {
                if (revision.equals(git.head())) {
                    gaps.add("待审提交中找不到 reactor POM " + root);
                }
                return;
            }
            var alternate = new LinkedHashSet<>(List.of(".mvn/", directory(root) + ".mvn/"));
            for (String prefix : alternate) {
                for (String file : List.of("maven.config", "extensions.xml")) {
                    String config = prefix + file;
                    loaded.add(config);
                    if (paths.contains(config)) {
                        gaps.add(config + " 可能改变实际构建组合，需有效模型报告");
                        buildOverrides = true;
                    }
                }
            }
            member(root);
            if (!activeFound.containsAll(profiles)) {
                gaps.add("无法从固定 POM 确认全部选定 profile，需有效模型报告");
            }
        }

        private void member(String path) {
            if (members.size() >= MAX_POMS) {
                gaps.add("reactor 超出可静态读取的模块范围");
                return;
            }
            if (!members.add(path)) {
                gaps.add("reactor 包含重复或循环登记的子模块 " + path);
                return;
            }
            Model model = model(path);
            if (model == null) {
                return;
            }
            if (!path.equals(root)) {
                collect(model);
            }
            for (var section : model.sections()) {
                for (var module : section.child("modules").map(n -> n.children("module")).orElse(List.of())) {
                    String declared = PomDetector.resolveField(module.text.toString().strip(), "module", model.properties()).value();
                    String candidate = declared == null ? null : resolve(path, MavenReactorScope.pomPath(declared)
                            ? declared : declared + "/pom.xml");
                    if (candidate == null) {
                        gaps.add(path + " 的子模块路径无法从固定提交解析");
                    } else {
                        member(candidate);
                    }
                }
            }
        }

        private Model model(String path) {
            if (models.containsKey(path)) {
                return models.get(path);
            }
            if (loaded.size() >= MAX_POMS || !outstanding.add(path)) {
                gaps.add("父 POM 过多或存在循环 " + path);
                return null;
            }
            loaded.add(path);
            try {
                var text = git.read(revision, path);
                if (text.isEmpty()) {
                    gaps.add("固定提交中找不到 " + path);
                    return null;
                }
                var pom = new Pom(path, text.get(), PomDetector.parse(text.get()));
                var element = pom.document().root();
                var parentNode = element.child("parent");
                Model parent = parentNode.map(parentEntry -> parent(pom, parentEntry)).orElse(null);
                var props = new LinkedHashMap<String, Xml.Node>();
                var managed = new LinkedHashMap<Coordinate, Declaration>();
                var direct = new LinkedHashMap<Coordinate, Declaration>();
                if (parent != null) {
                    props.putAll(parent.properties());
                    props.remove("project.artifactId");
                    props.remove("pom.artifactId");
                    managed.putAll(parent.managed());
                    direct.putAll(parent.direct());
                }
                var sections = sections(pom);
                sections.forEach(section -> props.putAll(PomDetector.properties(section)));
                // 子 POM 改写父 POM 已用的属性时，请 Maven 模型报告给出实际插值。
                boolean inheritedOverride = parent != null && props.entrySet().stream().anyMatch(entry ->
                        !entry.getKey().startsWith("project.") && !entry.getKey().startsWith("pom.")
                                && parent.properties().containsKey(entry.getKey())
                                && parent.properties().get(entry.getKey()) != entry.getValue());
                if (inheritedOverride) {
                    uncertain(path, "改写了继承属性，需核对有效插值");
                }
                for (var section : sections) {
                    declarations(pom, PomDetector.managed(section), props, managed, true);
                    declarations(pom, PomDetector.direct(section), props, direct, false);
                }
                boolean determinate = !buildOverrides && !ambiguous.contains(path) && (parent == null || parent.determinate());
                var model = new Model(pom, props, managed, direct, sections, determinate);
                models.put(path, model);
                return model;
            } finally {
                outstanding.remove(path);
            }
        }

        private List<Xml.Node> sections(Pom pom) {
            var rootElement = pom.document().root();
            var result = new ArrayList<Xml.Node>();
            result.add(rootElement);
            var active = new LinkedHashSet<String>();
            for (var section : pom.document().sections()) {
                if (section.profile() != null && profiles.contains(section.profile())) {
                    if (!active.add(section.profile())) {
                        uncertain(pom.path(), "重复定义 profile " + section.profile());
                    }
                    result.add(section.element());
                }
            }
            for (var profile : rootElement.child("profiles").map(n -> n.children("profile")).orElse(List.of())) {
                var id = profile.value("id");
                if (id == null || id.isBlank() || id.contains("${")) {
                    uncertain(pom.path(), "含无法标识的 profile");
                } else if (!active.contains(id) && profile.child("activation").stream().anyMatch(activation ->
                        activation.children.stream().anyMatch(key -> !key.name.equals("activeByDefault"))
                                || active.isEmpty() && "true".equals(activation.value("activeByDefault")))) {
                    uncertain(pom.path(), "profile " + id + " 需要实际激活证据");
                }
            }
            activeFound.addAll(active);
            return result;
        }

        private Model parent(Pom child, Xml.Node node) {
            String relative = node.value("relativePath");
            String path = resolve(child.path(), relative == null ? "../pom.xml" : relative);
            if (path != null && paths.contains(path)) {
                var candidate = model(path);
                if (candidate != null && List.of("groupId", "artifactId", "version").stream().allMatch(key -> {
                    var coordinate = candidate.properties().get("project." + key);
                    return coordinate != null && Objects.equals(node.value(key), coordinate.text.toString().strip());
                })) {
                    return candidate;
                }
            }
            uncertain(child.path(), "父 POM 需要有效模型报告");
            return null;
        }

        private void uncertain(String path, String reason) {
            ambiguous.add(path);
            gaps.add(path + " " + reason);
        }

        private void declarations(Pom pom, List<Xml.Node> rows, Map<String, Xml.Node> props,
                                  Map<Coordinate, Declaration> result, boolean management) {
            var seen = new LinkedHashSet<Coordinate>();
            for (var row : rows) {
                var coordinate = PomDetector.coordinate(row, props);
                if (coordinate.group() == null || coordinate.artifact() == null || coordinate.type() == null
                        || coordinate.classifier() == null || !coordinate.ga().matches("[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+")) {
                    uncertain(pom.path(), "直接依赖或管理坐标无法解析");
                    continue;
                }
                if (management && "pom".equals(coordinate.type())
                        && "import".equals(PomDetector.field(row, null, "scope", props, null, null).value())) {
                    gaps.add(pom.path() + " 导入 BOM " + coordinate.ga() + "，需核对有效依赖管理");
                    continue;
                }
                if (!seen.add(coordinate)) {
                    uncertain(pom.path(), "含重复依赖 " + coordinate.ga());
                }
                var prior = result.get(coordinate);
                var inherited = prior == null ? null : prior.versionDeclaration();
                result.put(coordinate, new Declaration(pom, row, row.value("version") == null && inherited != null
                        && inherited.node().value("version") != null ? inherited : null));
            }
        }

        private void collect(Model model) {
            // 影响插值或继承的模型不完整时，保留同 reactor 中独立可查的其他模块。
            if (!model.determinate()) {
                return;
            }
            model.direct().forEach((coordinate, declaration) -> {
                var manager = model.managed().get(coordinate);
                var versionDeclaration = declaration.versionDeclaration();
                var managerVersion = manager == null ? null : manager.versionDeclaration();
                var version = PomDetector.field(versionDeclaration.node(), managerVersion == null ? null : managerVersion.node(), "version",
                        model.properties(), null, null).value();
                if (version == null) {
                    gaps.add(model.pom().path() + " 无法确认 " + coordinate.ga() + " 的有效版本");
                    return;
                }
                var dependency = new Dependency(model.pom().path(), coordinate.ga(), version);
                var origin = versionDeclaration != declaration ? versionDeclaration
                        : versionDeclaration.node().value("version") == null ? managerVersion : null;
                uses.add(new Use(dependency, declaration, origin));
            });
        }

        private List<Conflict> conflicts() {
            return MavenReactorScope.conflicts(uses.stream().map(Use::dependency).toList());
        }

        private Hit hit(String target, List<Conflict> conflicts) {
            var rootModel = models.get(root);
            var locations = new LinkedHashSet<Evidence>();
            var causes = new LinkedHashSet<Evidence>();
            var chosen = new ArrayList<Map<String, String>>();
            locations.add(Review.evidence(revision, root, rootModel.pom().text(), rootModel.pom().document().root().line,
                    rootModel.pom().document().root().line, target));
            for (var use : uses) {
                var dependency = use.dependency();
                if (chosen.size() >= 32 || conflicts.stream().noneMatch(conflict -> conflict.coordinate().equals(dependency.coordinate())
                        && (conflict.firstModule().equals(dependency.module()) || conflict.secondModule().equals(dependency.module())))) {
                    continue;
                }
                chosen.add(Map.of("modulePom", dependency.module(), "coordinate", dependency.coordinate(), "version", dependency.version()));
                causes.add(location(use.declaration(), dependency.coordinate()));
                if (use.manager() != null) {
                    causes.add(location(use.manager(), dependency.coordinate()));
                }
            }
            locations.addAll(causes);
            String coordinates = String.join("、", conflicts.stream().map(Conflict::coordinate).distinct().limit(12).toList());
            return new Hit(MavenReactorScope.HIT_PREFIX + target, "子项目使用同一依赖的不同版本",
                    "同一 Maven reactor 中存在不同版本：" + coordinates,
                    "核对当前激活组合内证据所列子模块，统一相同 groupId 和 artifactId 的有效版本。",
                    List.copyOf(locations), List.copyOf(causes), null, null,
                    Map.of("activeProfileIds", profiles, "conflictingPairs", conflicts.size(), "sourceDependencies", chosen));
        }

        private Evidence location(Declaration declaration, String coordinate) {
            return Review.evidence(revision, declaration.pom().path(), declaration.pom().text(), declaration.node().line,
                    declaration.node().end, coordinate);
        }

        private boolean complete() { return gaps.isEmpty(); }
        private boolean touches(String path) { return path != null && loaded.contains(path); }
        private List<String> existingMembers() { return members.stream().filter(paths::contains).toList(); }
    }

    private static String directory(String path) {
        return path.substring(0, path.lastIndexOf('/') + 1);
    }

    private static String resolve(String from, String relative) {
        if (relative.isBlank() || relative.startsWith("/") || relative.contains("\\") || relative.contains(":")
                || relative.chars().anyMatch(Character::isISOControl)) {
            return null;
        }
        Path normalized = Path.of(directory(from) + relative).normalize();
        if (normalized.isAbsolute() || normalized.startsWith("..")) {
            return null;
        }
        return normalized.toString().replace('\\', '/');
    }
}
