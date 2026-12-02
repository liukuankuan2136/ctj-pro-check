package com.procheck.engine;

import com.procheck.engine.Review.*;
import java.util.*;
import java.util.regex.Pattern;

final class PomDetector implements Detector {
    private static final Pattern PROPERTY = Pattern.compile("\\$\\{([^{}]+)}");
    @Override public String id() { return "maven.direct-dependency"; }

    record Coordinate(String group, String artifact, String type, String classifier) {
        String ga() { return group + ":" + artifact; }
    }
    record Key(String profile, Coordinate coordinate) {}
    record Value(String raw, String value, String basis, String gap, List<Xml.Node> origins) {}
    record Dependency(Key key, Xml.Node node, Value version, Value scope) {}
    record Model(Map<Key, Dependency> dependencies, boolean unknownCoordinate) {}
    record Section(String profile, Xml.Node element, Map<String, Xml.Node> properties, List<Xml.Node> management) {}
    record Document(Xml.Node root, List<Section> sections, boolean unnamedDirectProfile, boolean unnamedProfile) {}

    @Override public Result scan(Input input) {
        Output out = new Output();
        for (String path : input.paths()) {
            if (!path.equals("pom.xml") && !path.endsWith("/pom.xml")) continue;
            String previous = input.previousPath(path);
            try {
                String baseText = input.git().read(input.git().base(), previous).orElse(null);
                String headText = input.git().read(input.git().head(), path).orElse(null);
                Model base = model(baseText);
                Model head = model(headText);
                List<Hit> baseHits = new ArrayList<>();
                List<Hit> headHits = new ArrayList<>();
                for (Dependency old : base.dependencies.values()) {
                    Map<?, ?> policy = policy(input, old.key.coordinate.ga());
                    Dependency current = head.dependencies.get(old.key);
                    if (blocked(policy) && current != null && !changed(old, current)) {
                        baseHits.add(hit(input, previous, baseText, old, policy, false, null));
                    }
                    if (current == null) {
                        summary(out, input, path, previous, old, null, policy);
                    }
                }
                boolean gap = false;
                for (Dependency current : head.dependencies.values()) {
                    Dependency old = base.dependencies.get(current.key);
                    Map<?, ?> policy = policy(input, current.key.coordinate.ga());
                    boolean different = old == null || changed(old, current);
                    if (different) summary(out, input, path, previous, old, current, policy);
                    if (different || blocked(policy)) gap |= current.version.gap != null || current.scope.gap != null;
                    if (blocked(policy)) headHits.add(hit(input, path, headText, current, policy, true, old));
                }
                out.compare(path, baseHits, headHits);
                if (gap) out.mark(path, "NOT_COVERED", "部分依赖版本或 scope 无法从本 POM 静态确定，详见依赖变更", "versionAndScope");
                if (base.unknownCoordinate || head.unknownCoordinate) {
                    out.mark(path, "NOT_COVERED", "部分依赖坐标无法从本 POM 静态确定", "coordinate");
                }
            } catch (RuntimeException e) {
                out.mark(path, "ERROR", e.getMessage());
            }
        }
        return out.result();
    }

    private static boolean changed(Dependency old, Dependency current) {
        return !equivalent(old.version, current.version) || !equivalent(old.scope, current.scope);
    }

    private static boolean equivalent(Value old, Value current) {
        if (!Objects.equals(old.value, current.value)) return false;
        return old.value != null || Objects.equals(old.raw, current.raw) && Objects.equals(old.gap, current.gap);
    }

    private static Model model(String document) {
        Map<Key, Dependency> dependencies = new LinkedHashMap<>();
        if (document == null) return new Model(dependencies, false);
        Document parsed = parse(document);
        boolean unknown = parsed.unnamedDirectProfile;
        for (Section section : parsed.sections) {
            unknown |= collect(section.element, section.profile, section.properties, section.management, parsed.root, dependencies);
        }
        return new Model(dependencies, unknown);
    }

    static Document parse(String document) {
        Xml.Node root = Xml.parse(document);
        if (!root.name.equals("project")) {
            throw new IllegalArgumentException("POM 缺少 project 根节点");
        }
        Map<String, Xml.Node> properties = properties(root);
        List<Xml.Node> globalManagement = managed(root);
        var sections = new ArrayList<Section>();
        sections.add(new Section(null, root, properties, globalManagement));
        boolean unnamedDirectProfile = false;
        boolean unnamedProfile = false;
        for (Xml.Node profile : root.child("profiles").map(n -> n.children("profile")).orElse(List.of())) {
            String id = profile.value("id");
            if (id == null || id.isBlank() || PROPERTY.matcher(id).find()) {
                unnamedDirectProfile |= !direct(profile).isEmpty();
                unnamedProfile |= !managed(profile).isEmpty();
                continue;
            }
            Map<String, Xml.Node> local = new HashMap<>(properties);
            local.putAll(properties(profile));
            var management = new ArrayList<>(globalManagement);
            management.addAll(managed(profile));
            sections.add(new Section(id, profile, local, List.copyOf(management)));
        }
        return new Document(root, List.copyOf(sections), unnamedDirectProfile, unnamedDirectProfile || unnamedProfile);
    }

    private static Map<String, Xml.Node> properties(Xml.Node root) {
        Map<String, Xml.Node> properties = new HashMap<>();
        root.child("properties").ifPresent(p -> p.children.forEach(n -> properties.put(n.name, n)));
        for (String key : List.of("groupId", "artifactId", "version")) {
            root.child(key).ifPresent(value -> {
                properties.put("project." + key, value);
                properties.put("pom." + key, value);
            });
        }
        return properties;
    }

    static List<Xml.Node> direct(Xml.Node root) {
        return root.child("dependencies").map(n -> n.children("dependency")).orElse(List.of());
    }

    private static List<Xml.Node> managed(Xml.Node root) {
        return root.child("dependencyManagement").map(PomDetector::direct).orElse(List.of());
    }

    private static boolean collect(Xml.Node section, String profile, Map<String, Xml.Node> properties,
                                   List<Xml.Node> managed, Xml.Node root, Map<Key, Dependency> result) {
        Map<Coordinate, Xml.Node> management = new HashMap<>();
        for (Xml.Node entry : managed) management.put(coordinate(entry, properties), entry);
        boolean bom = managed.stream().anyMatch(n -> "import".equals(resolve(n.value("scope"), properties).value));
        boolean unknown = false;
        for (Xml.Node node : direct(section)) {
            Coordinate c = coordinate(node, properties);
            unknown |= c.group == null || c.group.isBlank() || c.artifact == null || c.artifact.isBlank()
                    || c.type == null || c.type.isBlank() || c.classifier == null;
            // Preserve raw expressions in the declaration key when a coordinate cannot be resolved.
            Coordinate identity = new Coordinate(fallback(c.group, node.value("groupId")),
                    fallback(c.artifact, node.value("artifactId")), fallback(c.type, node.value("type")),
                    fallback(c.classifier, node.value("classifier")));
            Key key = new Key(profile, identity);
            Xml.Node managedNode = management.get(c);
            String gap = bom ? "外部 BOM 中的管理值未解析" : root.child("parent").isPresent()
                    ? "父 POM 未解析，无法确定继承值" : "本 POM 未声明或管理版本";
            Value version = field(node, managedNode, "version", properties, null, gap);
            Value scope = field(node, managedNode, "scope", properties, "compile", null);
            if (result.putIfAbsent(key, new Dependency(key, node, version, scope)) != null) {
                throw new IllegalArgumentException("POM 中重复的直接依赖 " + identity.ga());
            }
        }
        return unknown;
    }

    private static String fallback(String resolved, String raw) {
        return resolved != null ? resolved : raw == null ? "" : raw;
    }

    static Coordinate coordinate(Xml.Node node, Map<String, Xml.Node> props) {
        return new Coordinate(resolve(node.value("groupId"), props).value, resolve(node.value("artifactId"), props).value,
                resolve(Objects.requireNonNullElse(node.value("type"), "jar"), props).value,
                resolve(Objects.requireNonNullElse(node.value("classifier"), ""), props).value);
    }

    static Value field(Xml.Node node, Xml.Node managed, String name, Map<String, Xml.Node> props,
                               String defaultValue, String gap) {
        String raw = node.value(name);
        if (raw != null) return resolveField(raw, name, props);
        if (managed != null && managed.value(name) != null) {
            Value value = resolveField(managed.value(name), name, props);
            List<Xml.Node> origins = new ArrayList<>(value.origins);
            origins.add(managed);
            return new Value(value.raw, value.value, "dependencyManagement / " + value.basis, value.gap, origins);
        }
        return new Value(null, defaultValue, defaultValue == null ? "未解析" : "Maven 默认值", gap, List.of());
    }

    static Value resolveField(String raw, String name, Map<String, Xml.Node> props) {
        Value resolved = resolve(raw, props);
        String value = resolved.value;
        if (value != null && (value.isBlank() || "version".equals(name)
                && (value.startsWith("[") || value.startsWith("(") || Set.of("LATEST", "RELEASE").contains(value)))) {
            return new Value(raw, null, resolved.basis, "声明值无法确定实际 " + name + "：" + value, resolved.origins);
        }
        return resolved;
    }

    private static Value resolve(String raw, Map<String, Xml.Node> props) {
        if (raw == null) return new Value(null, null, "未声明", null, List.of());
        List<Xml.Node> origins = new ArrayList<>();
        String value = expand(raw, new HashSet<>(), props, origins);
        String basis = value == null ? "未解析表达式" : origins.isEmpty() ? "字面值" : "本 POM 属性";
        return new Value(raw, value, basis,
                value == null ? "无法静态展开表达式 " + raw : null, List.copyOf(origins));
    }

    private static String expand(String raw, Set<String> visiting, Map<String, Xml.Node> props, List<Xml.Node> origins) {
        var matcher = PROPERTY.matcher(raw);
        StringBuilder output = new StringBuilder();
        while (matcher.find()) {
            String name = matcher.group(1);
            Xml.Node property = props.get(name);
            if (property == null || visiting.size() >= 32 || !visiting.add(name)) return null;
            origins.add(property);
            String value = expand(property.text.toString().strip(), visiting, props, origins);
            visiting.remove(name);
            if (value == null) return null;
            matcher.appendReplacement(output, java.util.regex.Matcher.quoteReplacement(value));
        }
        String value = matcher.appendTail(output).toString();
        return value.contains("${") ? null : value;
    }

    private static Map<?, ?> policy(Input input, String ga) {
        if (!(input.parameters().get("policies") instanceof Map<?, ?> policies)) return Map.of();
        return policies.get(ga) instanceof Map<?, ?> match ? match : Map.of();
    }
    private static boolean blocked(Map<?, ?> policy) { return "DENIED".equals(policy.get("decision")); }

    private static void summary(Output out, Input input, String path, String previous, Dependency old,
                                Dependency current, Map<?, ?> policy) {
        Dependency declaration = current == null ? old : current;
        Coordinate c = declaration.key.coordinate;
        Map<String, Object> record = new LinkedHashMap<>();
        record.put("moduleKey", input.module().moduleKey());
        record.put("pomPath", current == null ? previous : path);
        record.put("line", declaration.node.line);
        record.put("changeType", current == null ? "REMOVED" : old == null ? "ADDED" : "CHANGED");
        record.put("groupId", c.group);
        record.put("artifactId", c.artifact);
        record.put("type", c.type);
        record.put("classifier", c.classifier);
        record.put("profile", declaration.key.profile);
        record.put("conditional", declaration.key.profile != null);
        record.put("before", fields(old));
        record.put("after", fields(current));
        record.put("versionBasis", declaration.version.basis);
        record.put("versionCoverage", declaration.version.gap == null ? "COVERED" : "NOT_COVERED");
        record.put("versionReason", declaration.version.gap);
        record.put("coordinateCoverage", c.group.isBlank() || c.artifact.isBlank() || c.ga().contains("${")
                ? "NOT_COVERED" : "COVERED");
        record.put("policyDecision", policy.containsKey("decision") ? policy.get("decision") : "REVIEW");
        record.put("policyReason", policy.containsKey("reason") ? policy.get("reason") : "无团队记录，需核对");
        record.put("policy", policy);
        out.summaries.computeIfAbsent("dependencyChanges", ignored -> new ArrayList<>()).add(record);
    }

    private static Map<String, Object> fields(Dependency d) {
        if (d == null) return null;
        Map<String, Object> values = new LinkedHashMap<>();
        values.put("line", d.node.line);
        values.put("version", d.version.value);
        values.put("declaredVersion", d.node.value("version"));
        values.put("versionExpression", d.version.raw);
        values.put("versionBasis", d.version.basis);
        values.put("versionReason", d.version.gap);
        values.put("scope", d.scope.value);
        values.put("declaredScope", d.node.value("scope"));
        values.put("scopeReason", d.scope.gap);
        return values;
    }

    private static Hit hit(Input input, String path, String text, Dependency dep, Map<?, ?> policy, boolean head, Dependency old) {
        String coordinate = dep.key.coordinate.ga();
        String symbol = (dep.key.profile == null ? "project" : dep.key.profile) + ":" + coordinate;
        String revision = head ? input.git().head() : input.git().base();
        Evidence evidence = Review.evidence(revision, path, text, dep.node.line, dep.node.end, symbol);
        List<Evidence> causes = new ArrayList<>();
        if (old == null) causes.add(evidence);
        else {
            if (!equivalent(old.version, dep.version)) addCauses(causes, dep.version, evidence, text);
            if (!equivalent(old.scope, dep.scope)) addCauses(causes, dep.scope, evidence, text);
        }
        return new Hit(dep.key.toString(), "直接依赖命中禁用策略", coordinate + "：" + policy.get("reason"),
                Objects.toString(policy.get("alternative"), "移除或替换依赖后复扫。"), List.of(evidence), causes, null,
                null, Map.of("coordinate", coordinate, "policy", policy, "coverageAspect", "coordinate"));
    }

    private static void addCauses(List<Evidence> causes, Value value, Evidence fallback, String text) {
        if (value.origins.isEmpty() || value.basis.startsWith("本 POM")) causes.add(fallback);
        for (Xml.Node origin : value.origins) {
            causes.add(Review.evidence(fallback.revision(), fallback.path(), text, origin.line, origin.end, fallback.symbol()));
        }
    }
}
