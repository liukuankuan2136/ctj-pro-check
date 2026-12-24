package com.procheck.cloud;

import java.io.IOException;
import java.nio.file.*;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.*;
import org.springframework.core.env.Environment;
import org.springframework.web.bind.annotation.*;
import static com.procheck.cloud.Values.*;

/** Only the configured repository and branch may read the independent replay. */
@RestController
@RequestMapping("/api/v1/repositories/{repo}/gate-review")
final class GateReviews {
    private final Access access;
    private final Datastore db;
    private final Environment env;
    private final AiInterpreter ai;
    private final Map<String,Object> proposals;

    GateReviews(Access access, Datastore db, Environment env, AiInterpreter ai) throws IOException {
        this.access = access;
        this.db = db;
        this.env = env;
        this.ai = ai;
        var asset = new org.springframework.core.io.ClassPathResource("voucher-proposals.json");
        this.proposals = db.parse(asset.getContentAsString(java.nio.charset.StandardCharsets.UTF_8));
    }

    @ExceptionHandler(Problem.class)
    org.springframework.http.ResponseEntity<?> problem(Problem e) {
        return org.springframework.http.ResponseEntity.status(e.status)
                .body(map("code", e.code, "message", e.getMessage(), "traceId", UUID.randomUUID().toString()));
    }

    private Map<String,Object> report(String repo, String branch) throws IOException {
        String path = env.getProperty("PROCHECK_GATE_REPORT");
        if (path == null || !repo.equals(env.getProperty("PROCHECK_GATE_REPO"))
                || !branch.equals(env.getProperty("PROCHECK_GATE_BRANCH"))
                || !access.repo(repo).targetBranches().contains(branch)) return map("available", false);
        Path file = Path.of(path);
        var full = object(db.parse(Files.readString(file)).get("full"));
        for (String k : List.of("baseSha", "headSha", "registrySha256"))
            if (!required(full,k).matches("[0-9a-f]{40}|[0-9a-f]{64}")) throw Problem.bad("报告标识无效");
        try {
            String hash = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(
                    db.encode(full).getBytes(java.nio.charset.StandardCharsets.UTF_8)));
            var caps = object(full.get("capabilities"));
            if (caps.keySet().containsAll(Set.of("download","detail","batch")) &&
                    "evasp.voucher.download-by-id".equals(full.get("interfaceId"))) caps.putAll(proposals);
            return map("available", true, "id", hash, "report", full,
                    "updated", Files.getLastModifiedTime(file).toInstant().toString());
        } catch (NoSuchAlgorithmException ex) { throw new IllegalStateException(ex); }
    }

    @GetMapping
    Object read(@RequestHeader(value="Authorization",required=false) String auth,
                @PathVariable String repo, @RequestParam String targetBranch) throws IOException {
        access.require(access.authenticate(auth), repo);
        var result = report(repo, targetBranch);
        if (result.containsKey("id")) result.put("history", db.many(
                "select payload from gate_review where repository_id=? and target_branch=? and report_id in (?, 'voucher-proposals-v1') order by revision desc",
                repo, targetBranch, result.get("id")));
        return result;
    }

    private Map<String,Object> context(String repo,String targetBranch,Map<String,Object> input) throws IOException {
        var result = report(repo, targetBranch);
        String id = required(input,"id"), cap = required(input,"capability"), key = required(input,"rule");
        if (!id.equals(result.get("id"))) throw Problem.conflict();
        var capabilities = object(object(result.get("report")).get("capabilities"));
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
        String id = proposals.containsKey(cap) ? "voucher-proposals-v1" : required(input,"id");
        String decision = required(input,"decision");
        var allowed = proposals.containsKey(cap) ? Set.of("ADOPT","REVISE","SKIP","PENDING") : Set.of("KEEP","ALLOW","PENDING");
        if (!allowed.contains(decision)) throw Problem.bad("复核意见无效");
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
