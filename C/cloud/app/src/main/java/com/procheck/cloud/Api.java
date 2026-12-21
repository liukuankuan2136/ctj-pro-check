package com.procheck.cloud;

import com.procheck.cloud.Access.*;
import org.springframework.http.*;
import org.springframework.web.bind.annotation.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.function.Predicate;
import static com.procheck.cloud.Values.*;

/** 管理页和 IDEA 客户端共用的 HTTP 入口，负责仓库鉴权、请求校验和问题操作。 */
@RestController
@RequestMapping("/api/v1")
final class Api {
    private final Access access;
    private final Rules rules;
    private final Runs runs;
    private final GitLab gitlab;
    private final Datastore db;
    private final EvidenceReports evidence;
    private final InterfaceCatalogService interfaces;
    private static final String AUTH = HttpHeaders.AUTHORIZATION;
    private static final String[] REVIEWERS = {"ADMIN", "REVIEWER"};

    Api(Access access, Rules rules, Runs runs, GitLab gitlab, Datastore db, EvidenceReports evidence,
        InterfaceCatalogService interfaces) {
        this.access = access; this.rules = rules; this.runs = runs; this.gitlab = gitlab; this.db = db;
        this.evidence = evidence; this.interfaces = interfaces;
    }

    /** 外部契约加载状态；只对至少一个仓库的 ADMIN 开放。 */
    @GetMapping("/interface-status")
    Object interfaceStatus(@RequestHeader(value = AUTH, required = false) String auth) {
        User actor = user(auth);
        boolean admin = access.repos(actor).stream()
                .anyMatch(repo -> actor.roles(repo.repositoryId()).contains("ADMIN"));
        if (!admin) throw Problem.forbidden();
        return interfaces.status();
    }

    @PostMapping("/repositories/{repo}/evidence")
    @ResponseStatus(HttpStatus.CREATED)
    Object submitEvidence(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String repo,
                          @RequestBody Map<String, Object> request) {
        User actor = user(auth);
        return evidence.submit(actor, access.require(actor, repo), request);
    }

    @GetMapping("/repositories/{repo}/evidence/{id}")
    Object readEvidence(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String repo,
                        @PathVariable String id) {
        User actor = user(auth);
        return evidence.read(actor, access.require(actor, repo), id);
    }

    @GetMapping("/me")
    Object me(@RequestHeader(value = AUTH, required = false) String auth) { return user(auth).publicData(); }

    @GetMapping("/repositories")
    Object repositories(@RequestHeader(value = AUTH, required = false) String auth) {
        User user = user(auth);
        return map("items", access.repos(user).stream().map(r -> {
            var item = r.publicData();
            item.putAll(map("targetBranches", r.targetBranches(), "roles", user.roles(r.repositoryId())));
            if (r.remoteUrl() != null) item.put("remoteUrl", r.remoteUrl());
            return item;
        }).toList());
    }
    @GetMapping("/repositories/resolve")
    Object resolve(@RequestHeader(value = AUTH, required = false) String auth, @RequestParam String remote) {
        return access.resolve(user(auth), remote).publicData();
    }
    @GetMapping("/repositories/{repo}/effective-rules")
    Object effective(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String repo, @RequestParam String targetBranch) {
        return db.atomic(() -> rules.effective(access.require(user(auth), repo), targetBranch));
    }
    @GetMapping("/repositories/{repo}/rule-catalog")
    Object ruleCatalog(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String repo,
                       @RequestParam String targetBranch, @RequestParam(required = false) String q,
                       @RequestParam(required = false) String chapter, @RequestParam(required = false) String section,
                       @RequestParam(required = false) String level, @RequestParam(required = false) String capability,
                       @RequestParam(defaultValue = "false") boolean handbookOnly,
                       @RequestParam(required = false) String cursor, @RequestParam(defaultValue = "50") int limit) {
        User actor = user(auth);
        var query = new Rules.CatalogQuery(q, chapter, section, level, capability, handbookOnly);
        return db.atomic(() -> {
            var catalog = rules.searchCatalog(access.require(actor, repo), targetBranch, query);
            var result = page(catalog.entries(), List.of(repo, targetBranch, query), cursor, limit);
            result.putAll(map("total", catalog.entries().size(), "handbookCount", catalog.handbookCount(),
                    "snapshotId", catalog.snapshotId(), "sections", catalog.sections()));
            return result;
        });
    }
    @GetMapping("/repositories/{repo}/rule-draft")
    Object draft(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String repo, @RequestParam String targetBranch) {
        User actor = user(auth);
        return db.atomic(() -> rules.draft(access.require(actor, repo, "ADMIN"), targetBranch, actor));
    }
    @PutMapping("/repositories/{repo}/rule-draft")
    Object saveDraft(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String repo, @RequestParam String targetBranch,
                     @RequestBody Map<String, Object> request) {
        User actor = user(auth);
        return rules.saveDraft(access.require(actor, repo, "ADMIN"), targetBranch, actor, request);
    }
    @PostMapping("/repositories/{repo}/rule-releases/preview")
    Object preview(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String repo, @RequestBody Map<String, Object> request) {
        return db.atomic(() -> rules.preview(access.require(user(auth), repo, "ADMIN"), request));
    }
    @PostMapping("/repositories/{repo}/rule-releases")
    @ResponseStatus(HttpStatus.CREATED)
    Object publish(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String repo, @RequestBody Map<String, Object> request) {
        User actor = user(auth);
        return rules.publish(access.require(actor, repo, "ADMIN"), actor, request);
    }
    @GetMapping("/repositories/{repo}/merge-requests")
    Object mrs(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String repo,
               @RequestParam(required = false) String targetBranch) {
        access.require(user(auth), repo);
        return db.atomic(() -> map("items", runs.mrs(repo).stream().filter(mr -> targetBranch == null || targetBranch.equals(mr.get("targetBranch"))).toList()));
    }
    @GetMapping("/repositories/{repo}/merge-requests/{iid}/runs")
    Object listRuns(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String repo, @PathVariable long iid,
                    @RequestParam(required = false) String cursor, @RequestParam(defaultValue = "50") int limit) {
        access.require(user(auth), repo);
        return db.atomic(() -> page(runRows(runs.listRuns(repo, iid)), List.of(repo, iid), cursor, limit));
    }
    @GetMapping("/repositories/{repo}/branch-runs")
    Object branchRuns(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String repo,
                      @RequestParam String targetBranch, @RequestParam(required = false) String cursor,
                      @RequestParam(defaultValue = "50") int limit) {
        Repo repository = access.require(user(auth), repo);
        return db.atomic(() -> page(runRows(runs.listBranchRuns(repository, targetBranch)), List.of(repo, targetBranch), cursor, limit));
    }
    private static List<Map<String, Object>> runRows(List<Map<String, Object>> items) {
        return items.stream().map(r -> map("runId", r.get("runId"), "baseSha", r.get("baseSha"),
                "headSha", r.get("headSha"), "snapshotId", r.get("snapshotId"), "status", r.get("status"),
                "createdAt", r.get("createdAt"), "attempt", r.get("attempt"))).toList();
    }
    @GetMapping("/runs/{id}")
    Object run(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String id) {
        User actor = user(auth);
        return db.atomic(() -> {
            var run = runs.run(id);
            access.require(actor, str(run, "repositoryId"));
            run.put("ruleSnapshot", rules.snapshot(str(run, "snapshotId")));
            return run;
        });
    }
    @GetMapping("/runs/{id}/dependency-changes")
    Object dependencyChanges(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String id) {
        User actor = user(auth);
        var run = runs.run(id);
        access.require(actor, str(run, "repositoryId"));
        return map("runId", id, "baseSha", run.get("baseSha"), "headSha", run.get("headSha"),
                "snapshotId", run.get("snapshotId"), "items", run.get("dependencyChanges"));
    }
    @PostMapping("/demo/scan")
    @ResponseStatus(HttpStatus.ACCEPTED)
    Object demo(@RequestHeader(value = AUTH, required = false) String auth) {
        User actor = user(auth);
        if (!access.demo) throw Problem.missing();
        return runs.enqueueDemo(access.require(actor, Access.DEMO_REPO, REVIEWERS), false);
    }
    @PostMapping("/repositories/{repo}/branch-runs")
    @ResponseStatus(HttpStatus.ACCEPTED)
    Object scanBranch(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String repo,
                      @RequestParam String targetBranch) {
        return runs.enqueueBranch(access.require(user(auth), repo, REVIEWERS), targetBranch);
    }
    @PostMapping("/repositories/{repo}/merge-requests/{iid}/rescan")
    @ResponseStatus(HttpStatus.ACCEPTED)
    Object rescan(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String repo, @PathVariable long iid) {
        return gitlab.refresh(access.require(user(auth), repo, REVIEWERS), iid, true);
    }
    @PostMapping("/integrations/gitlab/webhook")
    @ResponseStatus(HttpStatus.ACCEPTED)
    Object webhook(@RequestHeader(value = "X-Gitlab-Token", required = false) String token,
                   @RequestHeader(value = "X-Gitlab-Event", required = false) String event,
                   @RequestBody Map<String, Object> request) {
        return gitlab.accept(token, event, request);
    }
    @GetMapping("/repositories/{repo}/members")
    Object members(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String repo, @RequestParam String role) {
        access.require(user(auth), repo, REVIEWERS);
        checkRole(role);
        return map("items", access.members(repo, role).stream().map(User::publicData).toList());
    }
    @GetMapping("/repositories/{repo}/findings")
    Object repositoryFindings(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String repo,
                              @RequestParam(required = false) String assignmentStatus, @RequestParam(required = false) String recipientRole,
                              @RequestParam(required = false) Long mrIid, @RequestParam(required = false) Boolean feedbackPending,
                              @RequestParam(defaultValue = "false") boolean includeResolved,
                              @RequestParam(required = false) String cursor, @RequestParam(defaultValue = "50") int limit) {
        access.require(user(auth), repo, REVIEWERS);
        checkRole(recipientRole);
        if (assignmentStatus != null && !Set.of("PENDING", "ASSIGNED").contains(assignmentStatus)) throw Problem.bad("无效指派状态");
        var query = Arrays.asList(repo, assignmentStatus, recipientRole, mrIid, feedbackPending, includeResolved);
        return list(repo, mrIid, recipientRole, includeResolved, cursor, limit, query, f ->
                (assignmentStatus == null || assignmentStatus.equals(f.get("assignmentStatus")))
                        && (feedbackPending == null || feedbackPending.equals(f.get("feedbackPending"))));
    }
    @GetMapping("/me/findings")
    Object myFindings(@RequestHeader(value = AUTH, required = false) String auth, @RequestParam String repositoryId,
                      @RequestParam(required = false) String recipientRole, @RequestParam(required = false) Long mrIid,
                      @RequestParam(defaultValue = "false") boolean includeResolved,
                      @RequestParam(required = false) String cursor, @RequestParam(defaultValue = "50") int limit) {
        User actor = user(auth);
        access.require(actor, repositoryId);
        checkRole(recipientRole);
        return list(repositoryId, mrIid, recipientRole, includeResolved, cursor, limit,
                Arrays.asList(actor.userId(), repositoryId, recipientRole, mrIid, includeResolved), f -> owns(actor, f));
    }
    private Object list(String repo, Long iid, String role, boolean resolved, String cursor, int limit, Object query,
                        Predicate<Map<String, Object>> extra) {
        return db.atomic(() -> {
            var mrs = runs.mrs(repo).stream().filter(r -> iid == null || iid == number(r, "mrIid")).toList();
            var active = new HashSet<Long>();
            for (var mr : mrs) if (Boolean.TRUE.equals(mr.get("active"))) active.add(number(mr, "mrIid"));
            var rows = (iid == null ? runs.findings(repo) : runs.findings(repo, iid)).stream()
                    .filter(f -> (resolved || !Runs.closed(f) && active.contains(number(f, "mrIid")))
                            && (role == null || role.equals(f.get("recipientRole"))) && extra.test(f)).map(this::dto).toList();
            var page = page(rows, query, cursor, limit);
            page.put("mergeRequests", mrs.stream().filter(m -> Boolean.TRUE.equals(m.get("active"))).toList());
            return page;
        });
    }
    private Map<String, Object> page(List<Map<String, Object>> rows, Object query, String cursor, int limit) {
        if (limit < 1 || limit > 100) throw Problem.bad("limit 必须在 1 到 100 之间");
        String revision = Runs.hash(db.encode(List.of(query, limit, rows)));
        int start = 0;
        if (cursor != null) {
            try {
                String[] parts = new String(Base64.getUrlDecoder().decode(cursor), StandardCharsets.UTF_8).split(":", -1);
                if (parts.length != 2 || !revision.equals(parts[0])) throw Problem.changed();
                start = Integer.parseInt(parts[1]);
                if (start < 0 || start >= rows.size()) throw Problem.changed();
            } catch (IllegalArgumentException e) { throw Problem.changed(); }
        }
        int end = Math.min(start + limit, rows.size());
        String next = end == rows.size() ? null : Base64.getUrlEncoder().withoutPadding().encodeToString(
                (revision + ":" + end).getBytes(StandardCharsets.UTF_8));
        return map("items", rows.subList(start, end), "nextCursor", next);
    }
    @GetMapping("/findings/{id}")
    Object detail(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String id) {
        User actor = user(auth);
        return db.atomic(() -> detailDto(readable(actor, id)));
    }
    @PostMapping("/findings/{id}/actions")
    Object action(@RequestHeader(value = AUTH, required = false) String auth, @PathVariable String id,
                  @RequestBody Map<String, Object> request) {
        User actor = user(auth);
        String action = required(request, "action");
        if ("REQUEST_RESCAN".equals(action)) {
            // 按 GitLab Webhook 和手动刷新的顺序获取锁，再在同一事务中处理运行记录和待办操作。
            synchronized (gitlab) { return applyAction(actor, id, request, action); }
        }
        return applyAction(actor, id, request, action);
    }
    private Object applyAction(User actor, String id, Map<String, Object> request, String action) {
        // 版本检查、待办修改与历史记录共用事务，冲突请求不会留下部分修改。
        return db.atomic(() -> {
            var f = readable(actor, id);
            String repoId = str(f, "repositoryId");
            long iid = number(f, "mrIid");
            var mr = runs.mr(repoId, iid);
            if (Runs.closed(f) || !Boolean.TRUE.equals(mr.get("active"))) throw Problem.conflict();
            if (number(request, "expectedVersion") != number(f, "version")) throw Problem.conflict();
            String note = required(request, "note");
            Object previous = f.get("status");
            Object oldAssignee = f.get("assigneeId");
            var context = runs.run(str(mr, "currentRunId"));
            switch (action) {
                case "ASSIGN" -> {
                    if (!access.reviewer(actor, repoId)) throw Problem.forbidden();
                    String target = required(request, "targetUserId");
                    if (access.members(repoId, str(f, "recipientRole")).stream().noneMatch(u -> u.userId().equals(target))) {
                        throw Problem.bad("目标用户不具有对应仓库角色");
                    }
                    f.putAll(map("assigneeId", target, "assignmentStatus", "ASSIGNED", "assignmentReason", note, "assignmentCommitSha", null));
                }
                case "REPORT_FALSE_POSITIVE" -> {
                    if (!owns(actor, f)) throw Problem.forbidden();
                    f.put("feedbackPending", true);
                }
                case "REQUEST_RESCAN" -> {
                    if (!owns(actor, f)) throw Problem.forbidden();
                    if (!"STATIC".equals(f.get("source"))) throw Problem.bad("业务问题由评审人工验证");
                    var accepted = gitlab.refresh(access.repo(repoId), iid, true);
                    if (str(accepted, "runId") == null) throw Problem.conflict();
                    context = runs.run(str(accepted, "runId"));
                    f = runs.finding(id);
                    f.put("status", "AWAITING_RESCAN");
                }
                case "CONFIRM_VERIFIED", "DISMISS", "REJECT_FEEDBACK" -> {
                    if (!access.reviewer(actor, repoId)) throw Problem.forbidden();
                    if (!Objects.equals(required(request, "reviewedHeadSha"), mr.get("headSha"))) throw Problem.conflict();
                    if ("CONFIRM_VERIFIED".equals(action)) {
                        if (!"NEEDS_VERIFICATION".equals(f.get("status"))) throw Problem.bad("仅业务待验证问题可人工确认");
                        f.putAll(map("status", "RESOLVED", "resolvedHeadSha", mr.get("headSha"), "resolvedRunId", context.get("runId"),
                                "resolvedSnapshotId", context.get("snapshotId")));
                    } else if ("DISMISS".equals(action)) f.put("status", "DISMISSED");
                    else if (!Boolean.TRUE.equals(f.get("feedbackPending"))) throw Problem.bad("没有待处理的误报反馈");
                    f.put("feedbackPending", false);
                }
                default -> throw Problem.bad("未知处置动作");
            }
            f.put("version", number(f, "version") + 1);
            runs.saveFinding(f);
            runs.history(f, action, actor.displayName(), note, previous, oldAssignee, context);
            return detailDto(f);
        });
    }

    private User user(String auth) { return access.authenticate(auth); }
    private boolean owns(User actor, Map<String, Object> finding) {
        return actor.userId().equals(finding.get("assigneeId")) && "ASSIGNED".equals(finding.get("assignmentStatus"))
                && actor.roles(str(finding, "repositoryId")).contains(str(finding, "recipientRole"));
    }
    private Map<String, Object> readable(User actor, String id) {
        var f = runs.finding(id);
        if (!owns(actor, f) && !access.reviewer(actor, str(f, "repositoryId"))) throw Problem.forbidden();
        return f;
    }
    private Map<String, Object> detailDto(Map<String, Object> f) {
        var result = dto(f);
        result.put("history", runs.history(str(f, "findingId")));
        return result;
    }
    private Map<String, Object> dto(Map<String, Object> f) {
        var result = new LinkedHashMap<>(f);
        for (String field : List.of("identityKey", "semanticKey", "occurrence", "ruleFingerprint")) result.remove(field);
        return result;
    }
    private void checkRole(String role) {
        if (role != null && !Set.of("DEVELOPER", "PRODUCT").contains(role)) throw Problem.bad("无效接收角色");
    }

    @ExceptionHandler(Problem.class)
    ResponseEntity<?> problem(Problem e) {
        var body = map("code", e.code, "message", e.getMessage(), "traceId", UUID.randomUUID().toString());
        if (e.details != null) body.put("details", e.details);
        return ResponseEntity.status(e.status).body(body);
    }
    @ExceptionHandler({org.springframework.web.bind.MissingRequestValueException.class,
            org.springframework.web.method.annotation.MethodArgumentTypeMismatchException.class,
            org.springframework.http.converter.HttpMessageNotReadableException.class})
    ResponseEntity<?> malformed(Exception e) { return problem(Problem.bad("请求格式无效")); }
}
