package com.procheck.cloud;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.*;
import org.springframework.core.env.Environment;
import org.springframework.core.io.ClassPathResource;
import org.springframework.core.io.FileSystemResource;
import org.springframework.core.io.Resource;
import org.springframework.web.bind.annotation.*;
import static com.procheck.cloud.Values.*;

/**
 * Generic gate-review adapter. Business identifiers, candidate resources, capability
 * combinations, report scope and legacy report mappings come from the protected B config
 * named by PROCHECK_GATE_REVIEW_ADAPTER (default classpath:gate-review.json).
 */
@RestController
@RequestMapping("/api/v1/repositories/{repo}/gate-review")
final class GateReviews {
    private final Access access;
    private final Datastore db;
    private final Environment env;
    private final AiInterpreter ai;
    private final Map<String,Object> adapter;
    private final List<CandidateResource> resources = new ArrayList<>();
    private final List<String> adapterGaps = new ArrayList<>();

    private record CandidateResource(String name, String reportId, Set<String> interfaceIds,
                                     Set<String> requiredCapabilities, Set<String> decisions,
                                     Map<String,Object> overlay) {
        Map<String,Object> capabilities() { return object(overlay); }
    }

    GateReviews(Access access, Datastore db, Environment env, AiInterpreter ai) {
        this.access = access;
        this.db = db;
        this.env = env;
        this.ai = ai;
        Map<String,Object> loaded = null;
        try {
            String configured = env.getProperty("PROCHECK_GATE_REVIEW_ADAPTER");
            String location = configured == null || configured.isBlank() ? "classpath:gate-review.json" : configured;
            loaded = db.parse(readResource(location));
            validateAdapter(loaded);
            for (Map<String,Object> item : objects(loaded.get("candidateResources"))) {
                String name = required(item, "name"), resource = required(item, "resource"), reportId = required(item, "reportId");
                Map<String,Object> overlay = db.parse(readResource(resource));
                resources.add(new CandidateResource(name, reportId,
                        new LinkedHashSet<>(stringList(item, "interfaceIds")),
                        new LinkedHashSet<>(stringList(item, "requiredCapabilities")),
                        new LinkedHashSet<>(stringList(item, "decisions")), overlay));
            }
        } catch (Exception ex) {
            loaded = null;
            resources.clear();
            adapterGaps.add(ex instanceof java.nio.file.NoSuchFileException || ex instanceof java.io.FileNotFoundException
                    ? "MISSING_GATE_REVIEW_ADAPTER" : "INVALID_GATE_REVIEW_ADAPTER");
        }
        this.adapter = loaded;
    }

    private static String readResource(String location) throws IOException {
        if (location.startsWith("classpath:")) {
            return new String(new ClassPathResource(location.substring("classpath:".length())).getInputStream().readAllBytes(), StandardCharsets.UTF_8);
        }
        if (location.startsWith("file:")) {
            return new String(new FileSystemResource(location.substring("file:".length())).getInputStream().readAllBytes(), StandardCharsets.UTF_8);
        }
        ClassPathResource classpath = new ClassPathResource(location);
        if (classpath.exists()) return new String(classpath.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
        return Files.readString(Path.of(location), StandardCharsets.UTF_8);
    }

    private static void validateAdapter(Map<String,Object> data) {
        if (!(data.get("version") instanceof Number number) || number.intValue() != 1) throw Problem.bad("适配器版本无效");
        if (!(data.get("candidateResources") instanceof List<?>)) throw Problem.bad("缺少候选资源列表");
        Map<String,Object> review = object(data.get("reportReview"));
        if (stringList(review, "interfaceIds").isEmpty() || stringList(review, "requiredCapabilities").isEmpty()
                || stringList(review, "decisions").isEmpty()) throw Problem.bad("报告复核范围不完整");
        for (Map<String,Object> item : objects(data.get("candidateResources"))) {
            if (stringList(item, "interfaceIds").isEmpty() || stringList(item, "requiredCapabilities").isEmpty()
                    || stringList(item, "decisions").isEmpty()) throw Problem.bad("候选资源范围不完整");
            required(item, "resource");
            required(item, "reportId");
            required(item, "name");
        }
    }

    private static List<String> stringList(Map<String,Object> data, String key) {
        Object value = data.get(key);
        if (!(value instanceof List<?> list) || list.stream().anyMatch(v -> !(v instanceof String s) || s.isBlank())) {
            throw Problem.bad("缺少或无效的 " + key);
        }
        return list.stream().map(String.class::cast).toList();
    }

    @ExceptionHandler(Problem.class)
    org.springframework.http.ResponseEntity<?> problem(Problem e) {
        return org.springframework.http.ResponseEntity.status(e.status)
                .body(map("code", e.code, "message", e.getMessage(), "traceId", UUID.randomUUID().toString()));
    }

    private List<CandidateResource> matchingResources(Map<String,Object> full, Map<String,Object> caps) {
        String interfaceId = str(full, "interfaceId");
        List<CandidateResource> matches = new ArrayList<>();
        for (CandidateResource resource : resources) {
            if (interfaceId != null && resource.interfaceIds().contains(interfaceId)
                    && caps.keySet().containsAll(resource.requiredCapabilities())) matches.add(resource);
        }
        return matches;
    }

    private Map<String,Object> report(String repo, String branch) throws IOException {
        String path = env.getProperty("PROCHECK_GATE_REPORT");
        if (path == null || !repo.equals(env.getProperty("PROCHECK_GATE_REPO"))
                || !branch.equals(env.getProperty("PROCHECK_GATE_BRANCH"))
                || !access.repo(repo).targetBranches().contains(branch)) return map("available", false);
        if (adapter == null) return map("available", false, "reason", adapterGaps.isEmpty() ? "MISSING_GATE_REVIEW_ADAPTER" : adapterGaps.get(0),
                "gaps", adapterGaps);
        Path file = Path.of(path);
        var full = object(db.parse(Files.readString(file)).get("full"));
        for (String k : List.of("baseSha", "headSha", "registrySha256"))
            if (!required(full,k).matches("[0-9a-f]{40}|[0-9a-f]{64}")) throw Problem.bad("报告标识无效");
        try {
            String hash = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(
                    db.encode(full).getBytes(StandardCharsets.UTF_8)));
            var caps = object(full.get("capabilities"));
            for (CandidateResource resource : matchingResources(full, caps)) caps.putAll(resource.capabilities());
            return map("available", true, "id", hash, "report", full,
                    "updated", Files.getLastModifiedTime(file).toInstant().toString());
        } catch (NoSuchAlgorithmException ex) { throw new IllegalStateException(ex); }
    }

    private List<String> historyReportIds(Map<String,Object> result) {
        LinkedHashSet<String> ids = new LinkedHashSet<>();
        Map<String,Object> full = object(result.get("report"));
        Map<String,Object> caps = object(full.get("capabilities"));
        ids.add(required(result, "id"));
        Set<String> resourceNames = new LinkedHashSet<>();
        for (CandidateResource resource : matchingResources(full, caps)) {
            ids.add(resource.reportId());
            resourceNames.add(resource.name());
        }
        Map<String,Object> history = adapter.get("history") instanceof Map<?,?> ? object(adapter.get("history")) : Map.of();
        for (Map<String,Object> mapping : objects(history.getOrDefault("mappings", List.of()))) {
            if (mapping.get("resourceName") instanceof String name && resourceNames.contains(name)
                    && mapping.get("legacyReportId") instanceof String legacy && !legacy.isBlank()) {
                ids.add(legacy);
            }
        }
        for (Object legacy : history.getOrDefault("legacyReportIds", List.of()) instanceof List<?> list ? list : List.of()) {
            if (legacy instanceof String id && !id.isBlank() && resources.stream().anyMatch(r -> r.reportId().equals(id)
                    || resourceNames.contains(r.name()) && historyMappingMatches(history, r.name(), id))) ids.add(id);
        }
        return new ArrayList<>(ids);
    }

    private static boolean historyMappingMatches(Map<String,Object> history, String name, String legacy) {
        for (Map<String,Object> mapping : objects(history.getOrDefault("mappings", List.of()))) {
            if (name.equals(mapping.get("resourceName")) && legacy.equals(mapping.get("legacyReportId"))) return true;
        }
        return false;
    }

    @GetMapping
    Object read(@RequestHeader(value="Authorization",required=false) String auth,
                @PathVariable String repo, @RequestParam String targetBranch) throws IOException {
        access.require(access.authenticate(auth), repo);
        var result = report(repo, targetBranch);
        if (result.containsKey("id")) {
            List<String> ids = historyReportIds(result);
            String placeholders = String.join(",", Collections.nCopies(ids.size(), "?"));
            List<Object> params = new ArrayList<>(List.of(repo, targetBranch));
            params.addAll(ids);
            Map<String,Object> reportObj = object(result.get("report"));
            Map<String,Object> caps = object(reportObj.get("capabilities"));
            List<Map<String,Object>> history = new ArrayList<>();
            for (Map<String,Object> row : db.many("select payload from gate_review where repository_id=? and target_branch=? and report_id in (" + placeholders + ") order by revision desc", params.toArray())) {
                Object cap = row.get("capability"), rule = row.get("rule");
                if (cap instanceof String c && rule instanceof String r && caps.containsKey(c)
                        && object(caps.get(c)).get("checks") instanceof Map<?,?> checks && checks.containsKey(r)) history.add(row);
            }
            result.put("history", history);
        }
        return result;
    }

    private CandidateResource proposalResourceFor(String capability) {
        for (CandidateResource resource : resources) {
            for (String cap : resource.capabilities().keySet()) {
                if (cap.equals(capability)) return resource;
            }
        }
        return null;
    }

    private Map<String,Object> context(String repo,String targetBranch,Map<String,Object> input) throws IOException {
        var result = report(repo, targetBranch);
        String id = required(input,"id"), cap = required(input,"capability"), key = required(input,"rule");
        if (!id.equals(result.get("id"))) throw Problem.conflict();
        var capabilities = object(object(result.get("report")).get("capabilities"));
        if (!capabilities.containsKey(cap)) throw Problem.bad("未知能力");
        var check = object(object(object(capabilities.get(cap)).get("checks")).get(key));
        if (!Set.of("REVIEW","INCOMPLETE","PROPOSED").contains(required(check,"status"))) throw Problem.bad("该项无需复核");
        return object(capabilities.get(cap));
    }

    @PostMapping("/example")
    Object example(@RequestHeader(value="Authorization",required=false) String auth,
                   @PathVariable String repo, @RequestParam String targetBranch,
                   @RequestBody Map<String,Object> input) throws IOException {
        access.require(access.authenticate(auth),repo,"ADMIN","REVIEWER","PRODUCT");
        var cap = context(repo,targetBranch,input);
        String expected = required(input,"expected").strip(), key = required(input,"rule");
        if (expected.length()>2000) throw Problem.bad("预期行为最多 2000 字");
        var check = object(object(cap.get("checks")).get(key));
        return map("example",ai.example(required(cap,"title"), Objects.toString(check.get("title"),key),expected));
    }

    @PostMapping
    Object save(@RequestHeader(value="Authorization",required=false) String auth,
                @PathVariable String repo, @RequestParam String targetBranch,
                @RequestBody Map<String,Object> input) throws IOException {
        var actor = access.authenticate(auth);
        access.require(actor, repo, "ADMIN","REVIEWER","PRODUCT");
        context(repo,targetBranch,input);
        String cap = required(input,"capability"), key = required(input,"rule");
        CandidateResource proposal = proposalResourceFor(cap);
        Map<String,Object> review = object(adapter.get("reportReview"));
        String id;
        if (proposal != null) {
            id = proposal.reportId();
            if (!proposal.decisions().contains(required(input,"decision"))) throw Problem.bad("复核意见无效");
        } else {
            id = required(input,"id");
            if (!stringList(review, "decisions").contains(required(input,"decision"))) throw Problem.bad("复核意见无效");
        }
        String decision = required(input,"decision");
        var row = map("capability",cap,"rule",key,"decision",decision,"author",actor.displayName(),
                "userId",actor.userId(),"time",now());
        for (String field : List.of("expected","basis","example")) {
            String value = field.equals("example") && input.get(field)==null ? "" :
                    field.equals("example") && input.get(field) instanceof String s ? s.strip() : required(input,field).strip();
            if (value.length()>2000) throw Problem.bad("单项最多 2000 字");
            row.put(field,value);
        }
        return db.atomic(() -> {
            String current = db.scalar("select max(revision) from gate_review where repository_id=? and target_branch=? and report_id=? and capability=? and rule_key=?",
                    repo,targetBranch,id,cap,key);
            int revision = current == null ? 0 : Integer.parseInt(current);
            if (number(input,"revision") != revision) throw Problem.conflict();
            row.put("revision",revision+1);
            db.update("insert into gate_review(repository_id,target_branch,report_id,capability,rule_key,revision,payload) values(?,?,?,?,?,?,?)",
                    repo,targetBranch,id,cap,key,revision+1,db.encode(row));
            return row;
        });
    }
}
