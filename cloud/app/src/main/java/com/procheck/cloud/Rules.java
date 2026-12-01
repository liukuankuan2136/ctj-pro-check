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
    private final Map<String, Map<String, Object>> catalog = new LinkedHashMap<>();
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
        if (access.demo) seed(access.repo(Access.DEMO_REPO));
    }

    // Extension modules supply additional catalog documents and detector beans.
    void addCatalog(String resource) {
        for (var rule : objects(resource(resource).get("rules"))) {
            String key = key(required(rule, "ruleId"), required(rule, "ruleVersion"));
            if (catalog.putIfAbsent(key, rule) != null) throw new IllegalArgumentException("规则版本重复：" + key);
        }
    }

    private Map<String, Object> resource(String path) {
        try (var stream = Rules.class.getResourceAsStream(path)) {
            if (stream == null) throw new IllegalArgumentException("找不到资源 " + path);
            return db.parse(new String(stream.readAllBytes(), StandardCharsets.UTF_8));
        } catch (java.io.IOException e) { throw new IllegalStateException("规则资源读取失败", e); }
    }

    record Plan(Map<String, Object> definition, Map<String, Object> binding, Module module,
                Detector detector, String status, String reason) {}
    static String key(String id, String version) { return id + "@" + version; }
    static List<Module> modules(Map<String, Object> snapshot) {
        return objects(snapshot.get("modules")).stream()
                .map(m -> new Module(str(m, "moduleKey"), str(m, "pathPrefix"), Set.copyOf(((List<?>) m.get("stacks"))
                        .stream().map(String.class::cast).toList()))).toList();
    }

    private void seed(Repo repo) {
        db.atomic(() -> {
            if (currentId(repo, "main") != null) return null;
            var bindings = catalog.values().stream().filter(d -> !"BUSINESS".equals(d.get("source"))).map(d -> {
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

    private List<Map<String, Object>> validate(Repo repo, List<Map<String, Object>> bindings) {
        var conflicts = new ArrayList<Map<String, Object>>();
        var seen = new HashSet<List<String>>();
        for (var b : bindings) {
            String module = str(b, "moduleKey");
            String rule = str(b, "ruleId");
            var d = definition(b);
            String reason = null;
            if (d == null) reason = "未知规则或版本";
            else if (!seen.add(Arrays.asList(rule, module))) reason = "同一规则和范围存在重复绑定";
            else if (b.get("moduleKey") != null && (module == null || repo.modules().stream().noneMatch(m -> m.moduleKey().equals(module)))) {
                reason = "未知模块";
            } else if (!(b.get("enabled") instanceof Boolean)) reason = "enabled 必须是布尔值";
            else if (Boolean.TRUE.equals(b.get("enabled")) && !Set.of("DEVELOPER", "PRODUCT").contains(Objects.toString(b.get("recipientRole"), ""))) {
                reason = "启用规则需要明确接收角色";
            } else if (b.get("exception") != null && !validException(b.get("exception"))) {
                reason = "例外需要填写原因和有效的 ISO 8601 到期时间";
            } else {
                reason = validateParams(d, b);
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
                case "TEXT" -> value instanceof String s && !s.isBlank();
                case "PATHS" -> value instanceof List<?> l && l.stream().allMatch(Rules::relativePath);
                case "PACKAGE_PREFIXES" -> value instanceof List<?> l && !l.isEmpty() && l.stream().allMatch(p ->
                        p instanceof String s && s.matches("[\\p{javaJavaIdentifierStart}][\\p{javaJavaIdentifierPart}]*(\\.[\\p{javaJavaIdentifierStart}][\\p{javaJavaIdentifierPart}]*)*"));
                case "POLICY_SET" -> value instanceof Map<?, ?> m && m.entrySet().stream().allMatch(e -> validPolicy(e.getKey(), e.getValue()));
                default -> false;
            };
            if (!valid) return "无效参数 " + entry.getKey();
        }
        return null;
    }

    private static boolean validPolicy(Object coordinate, Object data) {
        return coordinate instanceof String ga && ga.matches("[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+")
                && data instanceof Map<?, ?> policy && Set.of("APPROVED", "DENIED").contains(Objects.toString(policy.get("decision"), ""))
                && policy.get("reason") instanceof String s && !s.isBlank();
    }
    private static boolean relativePath(Object data) {
        return data instanceof String path && !path.contains("\\") && !path.contains(":") && !path.contains("*")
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
        for (String rule : ruleIds) for (Module module : modules(snapshot)) {
            var selected = bindings.stream().filter(b -> rule.equals(str(b, "ruleId"))
                    && (b.get("moduleKey") == null || module.moduleKey().equals(b.get("moduleKey"))))
                    .min(Comparator.comparing(b -> b.get("moduleKey") == null)).orElse(null);
            var definition = definitions.stream().filter(d -> rule.equals(str(d, "ruleId"))
                    && (selected == null || Objects.equals(d.get("ruleVersion"), selected.get("ruleVersion")))).findFirst().orElse(null);
            if (definition == null) continue;
            plans.add(plan(definition, selected, module, at));
        }
        return plans;
    }

    private Plan plan(Map<String, Object> d, Map<String, Object> b, Module module, Instant at) {
        Detector detector = detectors.get(key(str(d, "detectorId"), str(d, "detectorVersion")));
        if (b == null || !Boolean.TRUE.equals(b.get("enabled"))) return new Plan(d, b, module, detector, "NOT_TRIGGERED", "未启用或未绑定到模块");
        String requiredStack = str(d, "stack");
        if (requiredStack != null && !module.stacks().contains(requiredStack)) {
            boolean unknown = module.stacks().isEmpty() || module.stacks().contains("UNKNOWN");
            return new Plan(d, b, module, detector, unknown ? "NOT_COVERED" : "NOT_TRIGGERED",
                    unknown ? "模块技术栈未确认" : "模块技术栈不适用");
        }
        if (b.get("exception") != null && validException(b.get("exception"))) {
            var exception = object(b.get("exception"));
            if (at.isBefore(Instant.parse(str(exception, "expiresAt")))) {
                return new Plan(d, b, module, detector, "NOT_TRIGGERED", "规则例外：" + str(exception, "reason"));
            }
        }
        String params = validateParams(d, b);
        if (params != null) return new Plan(d, b, module, detector, "NOT_COVERED", params);
        if (detector == null) return new Plan(d, b, module, null, "NOT_COVERED", "缺少检测器 " + d.get("detectorId") + "@" + d.get("detectorVersion"));
        return new Plan(d, b, module, detector, "READY", "已启用，符合模块适用条件");
    }

    private Map<String, Object> view(Map<String, Object> snapshot) {
        var groups = new LinkedHashMap<String, Map<String, Object>>();
        var effective = new HashSet<String>();
        for (var p : plans(snapshot, Instant.now())) {
            String id = str(p.definition, "ruleId");
            if (p.binding != null && Boolean.TRUE.equals(p.binding.get("enabled"))
                    && (p.definition.get("stack") == null || p.module.stacks().contains(p.definition.get("stack")))) effective.add(id);
            var rule = groups.computeIfAbsent(id, ignored -> {
                var info = new LinkedHashMap<>(p.definition);
                info.put("moduleReadiness", new ArrayList<Map<String, Object>>());
                info.put("activeModuleKeys", new ArrayList<String>());
                return info;
            });
            var modules = (List<Object>) rule.get("moduleReadiness");
            String recipient = p.binding == null ? null : str(p.binding, "recipientRole");
            modules.add(map("moduleKey", p.module.moduleKey(), "canTrigger", p.status.equals("READY"), "reason", p.reason,
                    "recipientRole", recipient, "detectorId", p.definition.get("detectorId"), "ruleVersion", p.definition.get("ruleVersion"),
                    "detectorVersion", p.definition.get("detectorVersion")));
            if (p.status.equals("READY")) ((List<Object>) rule.get("activeModuleKeys")).add(p.module.moduleKey());
            if (p.binding != null && p.binding.get("moduleKey") == null) rule.put("recipientRole", recipient);
            rule.put("activationReason", ((List<?>) rule.get("activeModuleKeys")).isEmpty() ? "没有可触发模块" : "已配置可触发模块");
        }
        return map("effectiveRuleCount", effective.size(), "modules", snapshot.get("modules"), "rules", List.copyOf(groups.values()));
    }
}
