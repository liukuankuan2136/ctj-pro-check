package com.procheck.cloud;

import com.procheck.cloud.Access.*;
import com.procheck.engine.Review.Detector;
import com.procheck.engine.Review.Module;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.*;
import static com.procheck.cloud.Values.*;

final class Rules {
    private final Datastore db;
    private final Map<String, Detector> detectors = new HashMap<>();
    private final Map<String, Map<String, Object>> builtInCatalog = new LinkedHashMap<>();
    private volatile Map<String, Map<String, Object>> catalog = Map.of();
    private volatile InterfaceSnapshot interfaceSnapshot = InterfaceSnapshot.empty();
    private final Map<String, Object> demoPolicies;

    Rules(List<Detector> providers, Datastore db, Access access) {
        this.db = db;
        for (Detector detector : providers) {
            if (detectors.putIfAbsent(key(detector.id(), detector.version()), detector) != null) {
                throw new IllegalArgumentException("检测器版本重复：" + detector.id());
            }
        }
        addCatalog("/rules/catalog.json");
        demoPolicies = resource("/rules/demo-policy.json");
        if (access.demo) {
            seed(access.repo(Access.DEMO_REPO));
        }
        addCatalog("/rules/songshan-1.7.0.json");
    }

    // Extension modules supply additional catalog documents and detector beans.
    synchronized void addCatalog(String resource) {
        for (var rule : objects(resource(resource).get("rules"))) {
            String key = key(required(rule, "ruleId"), required(rule, "ruleVersion"));
            if (interfaceSnapshot.catalog().containsKey(key)) {
                throw new IllegalArgumentException("规则版本与外部契约重复：" + key);
            }
            if (builtInCatalog.putIfAbsent(key, rule) != null) throw new IllegalArgumentException("规则版本重复：" + key);
        }
        publishCatalog();
    }

    /** 整份替换外部契约快照；检测器和规则目录一起生效，读方不会看到半套数据。 */
    synchronized void installInterfaceSnapshot(InterfaceSnapshot snapshot) {
        for (String key : snapshot.detectors().keySet()) {
            if (detectors.containsKey(key)) throw new IllegalArgumentException("检测器版本与内置检测器重复：" + key);
        }
        for (String key : snapshot.catalog().keySet()) {
            if (builtInCatalog.containsKey(key)) throw new IllegalArgumentException("规则版本与内置规则重复：" + key);
        }
        interfaceSnapshot = snapshot;
        publishCatalog();
    }

    private void publishCatalog() {
        var merged = new LinkedHashMap<>(builtInCatalog);
        merged.putAll(interfaceSnapshot.catalog());
        catalog = Collections.unmodifiableMap(merged);
    }

    Set<String> staticDetectorKeys() { return Set.copyOf(detectors.keySet()); }

    Set<String> builtInCatalogDetectorKeys() {
        var keys = new HashSet<String>();
        for (var rule : builtInCatalog.values()) {
            if (rule.get("detectorId") instanceof String detectorId && !detectorId.isBlank()) {
                Object version = rule.get("detectorVersion");
                keys.add(key(detectorId, version == null ? "1" : String.valueOf(version)));
            }
        }
        return keys;
    }

    private Map<String, Object> resource(String path) {
        try (var stream = Rules.class.getResourceAsStream(path)) {
            if (stream == null) throw new IllegalArgumentException("找不到资源 " + path);
            return db.parse(new String(stream.readAllBytes(), StandardCharsets.UTF_8));
        } catch (java.io.IOException e) { throw new IllegalStateException("规则资源读取失败", e); }
    }

    enum Activation {
        NAVIGATION("NOT_TRIGGERED"), NOT_APPLICABLE("NOT_TRIGGERED"), NOT_ENABLED("NOT_TRIGGERED"),
        EXCEPTED("NOT_TRIGGERED"), STACK_UNKNOWN("NOT_COVERED"), INVALID_PARAMETERS("NOT_COVERED"),
        MISSING_DETECTOR("NOT_COVERED"), EVIDENCE_REQUIRED("NOT_COVERED"), READY("READY"), EVIDENCE_READY("NOT_COVERED"),
        SUMMARY_READY("NOT_COVERED");

        final String coverage;

        Activation(String coverage) { this.coverage = coverage; }
    }

    private enum Applicability { APPLICABLE, NOT_APPLICABLE, UNKNOWN }

    record Plan(Map<String, Object> definition, Map<String, Object> binding, Module module,
                Detector detector, Activation activation, String reason) {
        String status() { return activation.coverage; }
        boolean canTrigger() {
            return activation == Activation.READY || activation == Activation.EVIDENCE_READY
                    || activation == Activation.SUMMARY_READY;
        }
    }

    record CatalogQuery(String q, String chapter, String section, String level, String capability, boolean handbookOnly) { }

    record CatalogSearch(List<Map<String, Object>> entries, List<Map<String, Object>> sections,
                         long handbookCount, Object snapshotId) { }

    static String key(String id, String version) { return id + "@" + version; }
    static List<Module> modules(Map<String, Object> snapshot) {
        return objects(snapshot.get("modules")).stream()
                .map(m -> new Module(str(m, "moduleKey"), str(m, "pathPrefix"), Set.copyOf(((List<?>) m.get("stacks"))
                        .stream().map(String.class::cast).toList()))).toList();
    }

    private void seed(Repo repo) {
        db.atomic(() -> {
            if (currentId(repo, "main") != null) return null;
            var bindings = catalog.values().stream()
                    .filter(d -> !"BUSINESS".equals(d.get("source")) && !"INTERFACE_IMPACT".equals(d.get("source")))
                    .map(d -> {
                var defaults = map("forbiddenPrefixes", List.of("com.example.shared.internal"), "publicEntry", "com.example.shared.DateUtils");
                Map<String, Object> params = map();
                Map<String, Object> definitions = object(d.get("parameters"));
                if (definitions.containsKey("forbiddenPrefixes")) params = defaults;
                if (definitions.containsKey("policies")) params = map("policies", demoPolicies);
                if (definitions.containsKey("allowedPaths")) params = map("allowedPaths", List.of(".mvn/wrapper/maven-wrapper.jar"));
                return map("ruleId", d.get("ruleId"), "ruleVersion", d.get("ruleVersion"), "moduleKey", null,
                        "enabled", true, "recipientRole", "DEVELOPER", "parameters", params);
            }).toList();
            saveSnapshot(repo, "main", "system", bindings);
            return null;
        });
    }

    void branch(Repo repo, String branch) {
        if (!repo.targetBranches().contains(branch)) throw Problem.missing();
    }
    String currentId(Repo repo, String branch) {
        branch(repo, branch);
        return db.scalar("SELECT snapshot_id FROM branch_state WHERE repo=? AND branch=?", repo.repositoryId(), branch);
    }
    Map<String, Object> snapshot(String id) {
        return id == null ? null : db.one("SELECT payload FROM snapshots WHERE id=?", id);
    }
    Map<String, Object> current(Repo repo, String branch) {
        String id = currentId(repo, branch);
        var current = snapshot(id);
        return current == null ? map("snapshotId", null, "bindings", List.of(), "definitions", List.of(),
                "modules", moduleData(repo)) : current;
    }
    private List<Map<String, Object>> moduleData(Repo repo) {
        return repo.modules().stream().map(m -> map("moduleKey", m.moduleKey(), "pathPrefix", m.pathPrefix(),
                "stacks", m.stacks().stream().sorted().toList())).toList();
    }
    private Map<String, Object> draftRow(Repo repo, String branch, User user) {
        return db.one("SELECT payload FROM drafts WHERE repo=? AND branch=? AND actor=?", repo.repositoryId(), branch, user.userId());
    }
    Map<String, Object> draft(Repo repo, String branch, User user) {
        var current = current(repo, branch);
        var draft = draftRow(repo, branch, user);
        if (draft == null) draft = map("targetBranch", branch, "basedOnSnapshotId", current.get("snapshotId"),
                "draftVersion", 0, "bindings", current.get("bindings"));
        draft.put("catalog", List.copyOf(catalog.values()));
        return draft;
    }
    Map<String, Object> saveDraft(Repo repo, String branch, User user, Map<String, Object> request) {
        return db.atomic(() -> {
            var draft = draft(repo, branch, user);
            if (number(draft, "draftVersion") != number(request, "draftVersion")) throw Problem.conflict();
            var result = map("targetBranch", branch, "basedOnSnapshotId", request.get("basedOnSnapshotId"),
                    "draftVersion", number(draft, "draftVersion") + 1, "bindings", objects(request.get("bindings")));
            db.update("MERGE INTO drafts KEY(repo,branch,actor) VALUES(?,?,?,?)",
                    repo.repositoryId(), branch, user.userId(), db.encode(result));
            result.put("catalog", List.copyOf(catalog.values()));
            return result;
        });
    }
    Map<String, Object> effective(Repo repo, String branch) {
        var current = current(repo, branch);
        var result = view(current);
        result.put("snapshotId", current.get("snapshotId"));
        result.put("bindings", current.get("bindings"));
        return result;
    }

    CatalogSearch searchCatalog(Repo repo, String branch, CatalogQuery query) {
        var current = current(repo, branch);
        var bindings = objects(current.get("bindings"));
        var publishedDefinitions = objects(current.get("definitions"));
        var moduleList = modules(current);
        var decisions = new ArrayList<Map<String, Object>>();
        var sections = new LinkedHashMap<String, Map<String, Object>>();
        long handbookCount = 0;
        Instant at = Instant.now();
        for (var catalogEntry : catalog.values()) {
            Map<String, Object> handbook = handbook(catalogEntry);
            if (!handbook.isEmpty()) {
                handbookCount++;
                String section = str(handbook, "sectionCode");
                sections.putIfAbsent(section, map("sectionCode", section, "section", handbook.get("section"),
                        "chapterNumber", handbook.get("chapterNumber"), "chapter", handbook.get("chapter")));
            }
            if (!matches(catalogEntry, handbook, query)) {
                continue;
            }
            var entry = new LinkedHashMap<>(catalogEntry);
            entry.put("capability", capability(catalogEntry));
            entry.put("relatedRules", relatedRules(str(catalogEntry, "ruleId"), catalogEntry));
            entry.put("moduleReadiness", moduleList.stream().map(module -> {
                var selected = selectBinding(bindings, str(catalogEntry, "ruleId"), module);
                boolean publishedVersion = selected != null
                        && Objects.equals(selected.get("ruleVersion"), catalogEntry.get("ruleVersion"));
                var definition = publishedVersion ? publishedDefinitions.stream()
                        .filter(d -> sameVersion(d, catalogEntry)).findFirst().orElse(catalogEntry) : catalogEntry;
                return readiness(plan(definition, publishedVersion ? selected : null, module, at, interfaceSnapshot));
            }).toList());
            decisions.add(entry);
        }
        return new CatalogSearch(decisions, List.copyOf(sections.values()), handbookCount, current.get("snapshotId"));
    }

    private boolean matches(Map<String, Object> d, Map<String, Object> handbook, CatalogQuery query) {
        if (query.handbookOnly && handbook.isEmpty()) {
            return false;
        }
        String search = query.q == null ? "" : query.q.strip().toLowerCase(Locale.ROOT);
        String name = str(d, "ruleId") + " " + str(d, "title") + " "
                + Objects.toString(handbook.get("chapter"), "") + " " + Objects.toString(handbook.get("section"), "");
        String level = handbook.isEmpty() ? null : Objects.toString(handbook.get("level"), "NAVIGATION");
        return name.toLowerCase(Locale.ROOT).contains(search)
                && (query.level == null || query.level.equalsIgnoreCase(level))
                && (query.section == null || query.section.equals(handbook.get("sectionCode")))
                && (query.chapter == null || query.chapter.equals(Objects.toString(handbook.get("chapterNumber"), ""))
                    || query.chapter.equals(handbook.get("chapter")))
                && (query.capability == null || query.capability.equalsIgnoreCase(capability(d)));
    }

    private static Map<String, Object> handbook(Map<String, Object> d) {
        return d.get("handbook") == null ? Map.of() : object(d.get("handbook"));
    }

    private static boolean sameVersion(Map<String, Object> left, Map<String, Object> right) {
        return Objects.equals(left.get("ruleId"), right.get("ruleId"))
                && Objects.equals(left.get("ruleVersion"), right.get("ruleVersion"));
    }

    private String capability(Map<String, Object> definition) {
        String explicit = str(definition, "capability");
        if (explicit != null) {
            return "AUTOMATED".equals(explicit) && detector(definition) == null ? "DETECTOR_UNAVAILABLE" : explicit;
        }
        return detector(definition) == null ? "DETECTOR_UNAVAILABLE" : "AUTOMATED";
    }

    List<Map<String, Object>> relatedRules(String ruleId, Map<String, Object> definition) {
        if (definition.get("relatedRules") != null) {
            return objects(definition.get("relatedRules"));
        }
        return catalog.values().stream().filter(d -> d.get("relatedRules") != null)
                .flatMap(d -> objects(d.get("relatedRules")).stream()
                        .filter(relation -> ruleId.equals(relation.get("ruleId")))
                        .map(relation -> map("ruleId", d.get("ruleId"), "relation", relation.get("relation"),
                                "gap", relation.get("gap"))))
                .toList();
    }

    Map<String, Object> preview(Repo repo, Map<String, Object> request) {
        String branch = required(request, "targetBranch");
        String current = currentId(repo, branch);
        var bindings = objects(request.get("bindings"));
        var conflicts = validate(repo, bindings);
        var result = view(candidate(repo, bindings));
        result.put("basedOnSnapshotId", request.get("basedOnSnapshotId"));
        result.put("currentSnapshotId", current);
        result.put("conflicts", conflicts);
        return result;
    }
    Map<String, Object> publish(Repo repo, User user, Map<String, Object> request) {
        return db.atomic(() -> {
            String branch = required(request, "targetBranch");
            String base = currentId(repo, branch);
            if (!Objects.equals(base, request.get("basedOnSnapshotId"))) throw Problem.conflict();
            var bindings = objects(request.get("bindings"));
            var conflicts = validate(repo, bindings);
            if (!conflicts.isEmpty()) throw Problem.bad("规则绑定存在冲突", conflicts);
            var snapshot = saveSnapshot(repo, branch, user.userId(), bindings);
            var draft = draftRow(repo, branch, user);
            if (draft != null && Objects.equals(base, draft.get("basedOnSnapshotId")) && bindings.equals(draft.get("bindings"))) {
                db.update("DELETE FROM drafts WHERE repo=? AND branch=? AND actor=?", repo.repositoryId(), branch, user.userId());
            }
            return map("snapshotId", snapshot.get("snapshotId"), "effectiveRuleCount", view(snapshot).get("effectiveRuleCount"));
        });
    }

    private Map<String, Object> saveSnapshot(Repo repo, String branch, String actor, List<Map<String, Object>> bindings) {
        String id = id("snapshot");
        var snapshot = candidate(repo, bindings);
        snapshot.putAll(map("snapshotId", id, "repositoryId", repo.repositoryId(), "targetBranch", branch, "publishedBy", actor, "publishedAt", now()));
        db.update("INSERT INTO snapshots VALUES(?,?,?,?)", id, repo.repositoryId(), branch, db.encode(snapshot));
        db.update("MERGE INTO branch_state KEY(repo,branch) VALUES(?,?,?)", repo.repositoryId(), branch, id);
        return snapshot;
    }

    private Map<String, Object> candidate(Repo repo, List<Map<String, Object>> bindings) {
        var definitions = bindings.stream().map(this::definition).filter(Objects::nonNull).distinct().toList();
        return map("bindings", bindings, "definitions", definitions, "modules", moduleData(repo));
    }
    private Map<String, Object> definition(Map<String, Object> binding) {
        return catalog.get(key(str(binding, "ruleId"), str(binding, "ruleVersion")));
    }

    Map<String, Object> evidenceDefinition(String ruleId, String version) {
        var definition = catalog.get(key(ruleId, version));
        if (definition == null || EvidenceChecks.find(definition) == null) {
            throw Problem.bad("未登记该规则版本的证据验证入口");
        }
        return definition;
    }

    private List<Map<String, Object>> validate(Repo repo, List<Map<String, Object>> bindings) {
        var conflicts = new ArrayList<Map<String, Object>>();
        var seen = new HashSet<List<String>>();
        for (var b : bindings) {
            String module = str(b, "moduleKey");
            String rule = str(b, "ruleId");
            var d = definition(b);
            String reason = null;
            if (d == null) {
                reason = "未知规则或版本";
            } else if ("NAVIGATION".equals(d.get("capability"))) {
                reason = "父条只用于导航，请绑定独立分项";
            } else if (!seen.add(Arrays.asList(rule, module))) {
                reason = "同一规则和范围存在重复绑定";
            } else if (b.get("moduleKey") != null && (module == null || repo.modules().stream().noneMatch(m -> m.moduleKey().equals(module)))) {
                reason = "未知模块";
            } else if (!(b.get("enabled") instanceof Boolean)) reason = "enabled 必须是布尔值";
            else if (Boolean.TRUE.equals(b.get("enabled")) && !Set.of("DEVELOPER", "PRODUCT").contains(Objects.toString(b.get("recipientRole"), ""))) {
                reason = "启用规则需要明确接收角色";
            } else if (b.get("exception") != null && !validException(b.get("exception"))) {
                reason = "例外需要填写原因和有效的 ISO 8601 到期时间";
            } else {
                reason = validateParams(d, b);
                if (reason == null && usesEvidenceScope(d) && Boolean.TRUE.equals(b.get("enabled"))
                        && !Objects.equals(module, Runs.owner(repo.modules(), str(params(b), "evidenceSubject")))) {
                    reason = "证据规则需要绑定证据对象所属的具体模块";
                }
            }
            if (reason != null) conflicts.add(map("ruleId", rule, "moduleKey", module, "reason", reason));
        }
        return conflicts;
    }

    private boolean validException(Object input) {
        try {
            var e = object(input);
            required(e, "reason");
            Instant.parse(required(e, "expiresAt"));
            return true;
        } catch (RuntimeException e) { return false; }
    }

    private String validateParams(Map<String, Object> definition, Map<String, Object> binding) {
        Map<String, Object> parameters;
        try { parameters = params(binding); }
        catch (Problem e) { return "parameters 必须为 JSON 对象"; }
        var declared = object(definition.get("parameters"));
        if (!declared.keySet().containsAll(parameters.keySet())) return "包含未登记的参数";
        for (var entry : declared.entrySet()) {
            Object value = parameters.get(entry.getKey());
            var spec = object(entry.getValue());
            if (value == null && (!Boolean.TRUE.equals(spec.get("required")) || !Boolean.TRUE.equals(binding.get("enabled")))) continue;
            boolean valid = switch (str(spec, "type")) {
                case "TEXT" -> value instanceof String s && !s.isBlank()
                        && (!(spec.get("allowedValues") instanceof List<?> allowed) || allowed.contains(s));
                case "MAVEN_REACTOR_TARGET" -> validReactorTarget(value);
                case "LIBRARY_RELEASE_TARGET" -> validLibraryRelease(value);
                case "POM_PATH" -> relativePath(value) && com.procheck.engine.MavenReactorScope.pomPath((String) value);
                case "JAVA_PATH" -> relativePath(value) && ((String) value).endsWith(".java");
                case "JAVA_API_SIGNATURE" -> value instanceof String target && com.procheck.engine.JavaApiEnumReturn.validTarget(target);
                case "MAVEN_COORDINATE" -> coordinate(value);
                case "ROUTING_SCOPE" -> value instanceof String target && HttpRoutingEvidence.validScope(target);
                case "TEXTS" -> value instanceof List<?> l && l.stream().allMatch(item ->
                        item instanceof String s && !s.isBlank() && s.equals(s.strip())
                                && (!(spec.get("itemPattern") instanceof String pattern) || s.matches(pattern)));
                case "PATHS" -> value instanceof List<?> l
                        && (!(spec.get("minItems") instanceof Number min) || l.size() >= min.intValue())
                        && l.stream().allMatch(item -> relativePath(item)
                        && (!(spec.get("suffixes") instanceof List<?> suffixes)
                            || suffixes.stream().anyMatch(suffix -> item.toString().endsWith(suffix.toString()))));
                case "LIBRARY_GROUPS" -> value instanceof Map<?, ?> groups && !groups.isEmpty()
                        && groups.entrySet().stream().allMatch(group -> group.getKey() instanceof String s && !s.isBlank()
                            && coordinates(group.getValue(), 2));
                case "DIRECT_DEPENDENCIES_BY_POM" -> value instanceof Map<?, ?> poms
                        && poms.entrySet().stream().allMatch(pom -> relativePath(pom.getKey())
                            && (pom.getKey().equals("pom.xml") || pom.getKey().toString().endsWith("/pom.xml"))
                            && coordinates(pom.getValue(), 1));
                case "PACKAGE_PREFIXES" -> value instanceof List<?> l && !l.isEmpty() && l.stream().allMatch(p ->
                        p instanceof String s && s.matches("[\\p{javaJavaIdentifierStart}][\\p{javaJavaIdentifierPart}]*(\\.[\\p{javaJavaIdentifierStart}][\\p{javaJavaIdentifierPart}]*)*"));
                case "POLICY_SET" -> value instanceof Map<?, ?> m && m.entrySet().stream().allMatch(e -> validPolicy(e.getKey(), e.getValue()));
                default -> false;
            };
            if (!valid) return "无效参数 " + entry.getKey();
        }
        return usesEvidenceScope(definition) && Boolean.TRUE.equals(binding.get("enabled"))
                ? EvidenceReports.bindingError(parameters) : null;
    }

    private static boolean usesEvidenceScope(Map<String, Object> definition) {
        return EvidenceChecks.find(definition) != null || EvidenceRollup.supports(definition);
    }

    private static boolean validReactorTarget(Object value) {
        if (!(value instanceof String target)) {
            return false;
        }
        try {
            com.procheck.engine.MavenReactorScope.profiles(target);
            return true;
        } catch (IllegalArgumentException e) {
            return false;
        }
    }

    private static boolean validLibraryRelease(Object value) {
        if (!(value instanceof String target)) {
            return false;
        }
        try {
            com.procheck.engine.MavenLibraryVersion.target(target);
            return true;
        } catch (IllegalArgumentException e) {
            return false;
        }
    }

    private static boolean validPolicy(Object coordinate, Object data) {
        return coordinate(coordinate)
                && data instanceof Map<?, ?> policy && Set.of("APPROVED", "DENIED").contains(Objects.toString(policy.get("decision"), ""))
                && policy.get("reason") instanceof String s && !s.isBlank();
    }
    private static boolean coordinate(Object value) {
        return value instanceof String ga && ga.matches("[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+");
    }
    private static boolean coordinates(Object value, int minimum) {
        return value instanceof List<?> list && list.size() >= minimum && new HashSet<>(list).size() == list.size()
                && list.stream().allMatch(Rules::coordinate);
    }
    static boolean relativePath(Object data) {
        return data instanceof String path && !path.contains("\\") && !path.contains(":") && !path.contains("*")
                && path.chars().noneMatch(Character::isISOControl)
                && Arrays.stream(path.split("/", -1)).noneMatch(p -> p.isBlank() || Set.of(".", "..").contains(p));
    }

    static Map<String, Object> params(Map<String, Object> binding) {
        return binding.get("parameters") == null ? Map.of() : object(binding.get("parameters"));
    }

    List<Plan> plans(Map<String, Object> snapshot, Instant at) {
        var plans = new ArrayList<Plan>();
        var bindings = objects(snapshot.get("bindings"));
        var ruleIds = bindings.stream().map(b -> str(b, "ruleId")).filter(Objects::nonNull).distinct().toList();
        var definitions = objects(snapshot.get("definitions"));
        List<Module> moduleList = modules(snapshot);
        var interfaces = interfaceSnapshot;
        for (String rule : ruleIds) {
            for (Module module : moduleList) {
                var selected = selectBinding(bindings, rule, module);
                definitions.stream().filter(d -> rule.equals(str(d, "ruleId"))
                                && (selected == null || sameVersion(d, selected))).findFirst()
                        .ifPresent(definition -> plans.add(plan(definition, selected, module, at, interfaces)));
            }
        }
        return plans;
    }

    private static Map<String, Object> selectBinding(List<Map<String, Object>> bindings, String rule, Module module) {
        return bindings.stream().filter(b -> rule.equals(str(b, "ruleId"))
                        && (b.get("moduleKey") == null || module.moduleKey().equals(b.get("moduleKey"))))
                .min(Comparator.comparing(b -> b.get("moduleKey") == null)).orElse(null);
    }

    List<List<String>> executionSignature(Map<String, Object> snapshot, Instant at) {
        return plans(snapshot, at).stream().map(p -> List.of(str(p.definition, "ruleId"),
                p.module.moduleKey(), p.activation.name())).toList();
    }

    private Detector detector(Map<String, Object> definition) {
        return detector(definition, interfaceSnapshot);
    }

    private Detector detector(Map<String, Object> definition, InterfaceSnapshot interfaces) {
        String key = key(str(definition, "detectorId"), str(definition, "detectorVersion"));
        Detector builtIn = detectors.get(key);
        return builtIn != null ? builtIn : interfaces.detectors().get(key);
    }

    private static Applicability applicability(Map<String, Object> definition, Module module) {
        String requiredStack = str(definition, "stack");
        List<?> alternatives = (List<?>) definition.getOrDefault("stackAlternatives",
                requiredStack == null ? List.of() : List.of(requiredStack));
        if (alternatives.isEmpty() || alternatives.stream().anyMatch(module.stacks()::contains)) {
            return Applicability.APPLICABLE;
        }
        return module.stacks().isEmpty() || module.stacks().contains("UNKNOWN")
                ? Applicability.UNKNOWN : Applicability.NOT_APPLICABLE;
    }

    private Plan plan(Map<String, Object> d, Map<String, Object> b, Module module, Instant at,
                      InterfaceSnapshot interfaces) {
        Detector detector = detector(d, interfaces);
        var scope = applicability(d, module);
        if ("NAVIGATION".equals(d.get("capability"))) {
            return new Plan(d, b, module, detector, Activation.NAVIGATION, "父条用于导航，请查看独立分项");
        }
        if (scope == Applicability.NOT_APPLICABLE) {
            return new Plan(d, b, module, detector, Activation.NOT_APPLICABLE, "模块技术栈不适用");
        }
        if (b == null || !Boolean.TRUE.equals(b.get("enabled"))) {
            String reason = detector == null ? "未启用或未绑定到模块。 " + missingReason(d) : "未启用或未绑定到模块";
            return new Plan(d, b, module, detector, Activation.NOT_ENABLED, reason);
        }
        if (scope == Applicability.UNKNOWN) {
            return new Plan(d, b, module, detector, Activation.STACK_UNKNOWN, "模块技术栈未确认");
        }
        if (b.get("exception") != null && validException(b.get("exception"))) {
            var exception = object(b.get("exception"));
            if (at.isBefore(Instant.parse(str(exception, "expiresAt")))) {
                return new Plan(d, b, module, detector, Activation.EXCEPTED, "规则例外：" + str(exception, "reason"));
            }
        }
        String params = validateParams(d, b);
        if (params != null) {
            return new Plan(d, b, module, detector, Activation.INVALID_PARAMETERS, params);
        }
        if (EvidenceRollup.supports(d)) {
            return new Plan(d, b, module, null, Activation.SUMMARY_READY, "已启用，汇总同一范围的分项证据");
        }
        if (EvidenceChecks.find(d) != null) {
            String reason = detector == null ? "已启用，按当前版本和环境验证结构化证据" : "已启用，分别执行源码检查和证据验证";
            return new Plan(d, b, module, detector, Activation.EVIDENCE_READY, reason);
        }
        if (detector == null) {
            Activation status = d.get("detectorId") == null && !"PENDING_IMPLEMENTATION".equals(d.get("capability"))
                    ? Activation.EVIDENCE_REQUIRED : Activation.MISSING_DETECTOR;
            return new Plan(d, b, module, null, status, missingReason(d));
        }
        return new Plan(d, b, module, detector, Activation.READY, "已启用，符合模块适用条件");
    }

    private static String missingReason(Map<String, Object> d) {
        return d.get("detectorId") == null ? Objects.toString(d.get("coverageBoundary"), "缺少检测能力")
                : "缺少检测器 " + d.get("detectorId") + "@" + d.get("detectorVersion");
    }

    private static Map<String, Object> readiness(Plan plan) {
        var binding = plan.binding;
        var d = plan.definition;
        return map("moduleKey", plan.module.moduleKey(), "canTrigger", plan.canTrigger(),
                "applicability", applicability(d, plan.module).name(), "activationStatus", plan.activation.name(),
                "publishedBinding", binding != null, "enabled", binding != null && Boolean.TRUE.equals(binding.get("enabled")),
                "reason", plan.reason, "recipientRole", binding == null ? null : binding.get("recipientRole"),
                "detectorAvailable", plan.detector != null,
                "detectorId", d.get("detectorId"), "ruleVersion", d.get("ruleVersion"), "detectorVersion", d.get("detectorVersion"));
    }

    private Map<String, Object> view(Map<String, Object> snapshot) {
        var groups = new LinkedHashMap<String, Map<String, Object>>();
        var effective = new HashSet<String>();
        for (var p : plans(snapshot, Instant.now())) {
            String id = str(p.definition, "ruleId");
            if (p.binding != null && Boolean.TRUE.equals(p.binding.get("enabled"))
                    && applicability(p.definition, p.module) == Applicability.APPLICABLE) {
                effective.add(id);
            }
            var rule = groups.computeIfAbsent(id, ignored -> {
                var info = new LinkedHashMap<>(p.definition);
                info.put("moduleReadiness", new ArrayList<Map<String, Object>>());
                info.put("activeModuleKeys", new ArrayList<String>());
                info.put("capability", capability(p.definition));
                info.put("relatedRules", relatedRules(id, p.definition));
                return info;
            });
            var modules = (List<Object>) rule.get("moduleReadiness");
            String recipient = p.binding == null ? null : str(p.binding, "recipientRole");
            modules.add(readiness(p));
            if (p.canTrigger()) {
                ((List<Object>) rule.get("activeModuleKeys")).add(p.module.moduleKey());
            }
            if (p.binding != null && p.binding.get("moduleKey") == null) rule.put("recipientRole", recipient);
            rule.put("activationReason", ((List<?>) rule.get("activeModuleKeys")).isEmpty() ? "没有可触发模块" : "已配置可触发模块");
        }
        long triggerable = groups.values().stream().filter(rule -> !((List<?>) rule.get("activeModuleKeys")).isEmpty()).count();
        return map("effectiveRuleCount", effective.size(), "triggerableRuleCount", triggerable,
                "modules", snapshot.get("modules"), "rules", List.copyOf(groups.values()));
    }
}
