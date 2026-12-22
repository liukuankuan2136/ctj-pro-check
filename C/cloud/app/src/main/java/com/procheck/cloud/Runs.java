package com.procheck.cloud;

import com.procheck.cloud.Access.*;
import com.procheck.engine.Review.*;
import com.procheck.engine.Review.Module;
import jakarta.annotation.PreDestroy;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.ApplicationEventPublisher;
import org.springframework.context.event.EventListener;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Supplier;
import static com.procheck.cloud.Values.*;

@Service
final class Runs {
    static final Set<String> ACTIVE = Set.of("QUEUED", "RUNNING");
    private static final String ENGINE = "0.1.0-static";
    private static final long BRANCH_RUN_IID = 0;
    private final Datastore db;
    private final Access access;
    private final Rules rules;
    private final EvidenceReports evidence;
    private final MirrorSync mirror;
    private final AiConfig aiConfig;
    private final GraphJobs graphs;
    private final ApplicationEventPublisher events;
    private final ExecutorService worker = new ThreadPoolExecutor(1, 1, 0L, TimeUnit.MILLISECONDS,
            new ArrayBlockingQueue<>(1), task -> new Thread(task, "procheck-scan"), new ThreadPoolExecutor.AbortPolicy());
    private final AtomicBoolean busy = new AtomicBoolean();
    private volatile boolean ready;

    Runs(Datastore db, Access access, Rules rules, EvidenceReports evidence, MirrorSync mirror,
         AiConfig aiConfig, ApplicationEventPublisher events, GraphJobs graphs) {
        this.graphs = graphs;
        this.db = db; this.access = access; this.rules = rules; this.evidence = evidence; this.mirror = mirror;
        this.aiConfig = aiConfig; this.events = events;
    }
    @PreDestroy void close() { worker.shutdownNow(); }

    record Revision(long iid, String base, String head, String source, String target, String url,
                    Long sourceProject, Long targetProject, String assignee, boolean active) {}
    record Observed(String rule, String module, String path, String identity, String fingerprint,
                    Map<String, Object> definition, Map<String, Object> binding, Hit hit, boolean fresh) {}
    record Scan(String status, List<Map<String, Object>> coverage, List<Observed> hits,
                Map<String, List<Map<String, Object>>> summaries, Set<String> executed, String reason) {}

    @EventListener(ApplicationReadyEvent.class)
    void recover() {
        db.atomic(() -> {
            for (var run : db.many("SELECT payload FROM runs WHERE payload LIKE '%\"graphImpact\"%PENDING%'")) {
                if (graphPending(run)) {
                    run.put("graphImpact", map("status", "INTERRUPTED"));
                    saveRun(run);
                }
            }
            if (access.demo) {
                var repo = access.repo(Access.DEMO_REPO);
                demoBase(repo);
            }
            for (var run : db.many("SELECT payload FROM runs WHERE status IN ('RUNNING','QUEUED') ORDER BY seq")) {
                run.put("status", isCurrent(run) ? "QUEUED" : "SUPERSEDED");
                if ("SUPERSEDED".equals(run.get("status"))) run.put("finishedAt", now());
                saveRun(run);
            }
            return null;
        });
        failStaleAi();
        ready = true;
    }

    @Scheduled(fixedDelay = 200)
    void schedule() {
        if (!ready || !busy.compareAndSet(false, true)) return;
        try {
            var claimed = db.atomic(() -> {
                var run = db.one("SELECT payload FROM runs WHERE status='QUEUED' ORDER BY seq FETCH FIRST ROW ONLY");
                if (run == null) return null;
                run.put("status", isCurrent(run) ? "RUNNING" : "SUPERSEDED");
                run.put(isCurrent(run) ? "startedAt" : "finishedAt", now());
                saveRun(run);
                return "RUNNING".equals(run.get("status")) ? run : null;
            });
            if (claimed == null) busy.set(false);
            else worker.execute(() -> {
                try { execute(claimed); }
                finally { busy.set(false); }
            });
        } catch (RuntimeException e) {
            busy.set(false);
            throw e;
        }
    }

    private String demoBase(Repo repo) {
        String key = "demo-base:" + repo.git();
        String base = db.scalar("SELECT entry_value FROM settings WHERE entry=?", key);
        if (base == null) {
            base = GitSnapshot.ref(repo.git(), "refs/heads/main");
            db.update("INSERT INTO settings VALUES(?,?)", key, base);
        }
        return base;
    }
    Map<String, Object> enqueueDemo(Repo repo, boolean retry) {
        return db.atomic(() -> {
            return enqueue(repo, new Revision(1, demoBase(repo), GitSnapshot.ref(repo.git(), "refs/heads/demo/review"),
                    "demo/review", "main", null, 1L, 1L, null, true), retry);
        });
    }

    Map<String, Object> enqueueBranch(Repo repo, String branch) {
        requireBranch(repo, branch);
        try { mirror.ensureBranch(repo, branch); }
        catch (IllegalArgumentException e) { throw Problem.sync(e.getMessage()); }
        String head;
        try { head = GitSnapshot.ref(repo.git(), "refs/heads/" + branch); }
        catch (IllegalArgumentException e) { throw Problem.bad("服务器的 Git 快照中没有该分支，请先同步"); }
        String base;
        try { base = GitSnapshot.ref(repo.git(), head + "^1"); }
        catch (IllegalArgumentException e) { throw Problem.bad("无法读取分支头的第一父提交，请确认已同步父提交"); }
        var rev = new Revision(BRANCH_RUN_IID, base, head, branch, branch, null, null, null, null, true);
        return db.atomic(() -> accepted(queue(repo, rev, false, null)));
    }

    Map<String, Object> enqueue(Repo repo, Revision rev, boolean retry) {
        if (rev.iid() <= BRANCH_RUN_IID) throw Problem.missing();
        return db.atomic(() -> {
            String repoId = repo.repositoryId();
            var mr = mr(repoId, rev.iid());
            if (!repo.targetBranches().contains(rev.target()) && (rev.active() || mr == null)) throw Problem.missing();
            if (mr == null) mr = map("repositoryId", repoId, "mrIid", rev.iid(), "currentRunId", null, "lastCompletedRunId", null);
            Object previousHead = mr.get("headSha");
            mr.putAll(map("sourceBranch", rev.source(), "targetBranch", rev.target(), "mrUrl", rev.url(), "active", rev.active(),
                    "sourceProjectId", rev.sourceProject(), "targetProjectId", rev.targetProject(), "mrAssignee", rev.assignee()));
            if (!rev.active()) {
                mr.put("currentRunId", null);
                saveMr(mr);
                return map("status", "HISTORICAL", "runId", null, "headSha", previousHead);
            }
            var run = queue(repo, rev, retry, mr.get("currentRunId"));
            if (Objects.equals(run.get("runId"), mr.get("currentRunId"))) {
                saveMr(mr);
                return accepted(run);
            }
            String head = str(run, "headSha");
            mr.putAll(map("baseSha", run.get("baseSha"), "headSha", head, "currentRunId", run.get("runId"), "status", "QUEUED"));
            saveMr(mr);
            if (previousHead != null && !head.equals(previousHead)) {
                for (var finding : findings(repoId, rev.iid())) {
                    if ("STATIC".equals(finding.get("source")) && "OPEN".equals(finding.get("status"))) {
                        transition(finding, "AWAITING_RESCAN", "HEAD_UPDATED", "system", "新的待审提交已进入检查", run);
                    }
                }
            }
            return accepted(run);
        });
    }

    private Map<String, Object> queue(Repo repo, Revision rev, boolean retry, Object currentRunId) {
        String base = GitSnapshot.requireSha(rev.base());
        String head = GitSnapshot.requireSha(rev.head());
        String snapshot = rules.currentId(repo, rev.target());
        if (snapshot == null) throw Problem.bad("目标分支还没有规则发布");
        Instant assessedAt = Instant.now();
        var released = rules.snapshot(snapshot);
        var planSignature = rules.executionSignature(released, assessedAt);
        var evidenceInputs = evidence.freeze(repo.repositoryId(), base, head, rules.plans(released, assessedAt), assessedAt);
        boolean branch = rev.iid() == BRANCH_RUN_IID;
        var inputs = new ArrayList<>(List.of(repo.repositoryId(), branch ? "BRANCH_HEAD" : rev.iid(),
                rev.target(), base, head, snapshot, ENGINE, planSignature));
        if (!evidenceInputs.isEmpty()) inputs.add(evidenceInputs);
        String task = hash(db.encode(inputs));
        var existing = db.one("SELECT payload FROM runs WHERE task_key=? ORDER BY attempt DESC FETCH FIRST ROW ONLY", task);
        if (existing != null && !retry && (branch ? ACTIVE.contains(existing.get("status"))
                : Objects.equals(currentRunId, existing.get("runId")))) {
            return existing;
        }
        String id = id("run");
        long attempt = existing == null ? 1 : number(existing, "attempt") + 1;
        var run = map("runId", id, "repositoryId", repo.repositoryId(), "mrIid", branch ? null : rev.iid(),
                "targetBranch", rev.target(), "sourceBranch", rev.source(), "mrUrl", rev.url(),
                "baseSha", base, "headSha", head, "engineVersion", ENGINE, "snapshotId", snapshot,
                "attempt", attempt, "status", "QUEUED", "createdAt", assessedAt.toString(),
                "executedRuleCount", 0, "createdFindingCount", 0,
                "coverage", List.of(), "dependencyChanges", List.of(), "rawHits", List.of(), "newHits", List.of());
        if (!evidenceInputs.isEmpty()) run.put("evidenceInputs", evidenceInputs);
        db.update("INSERT INTO runs(id,repo,iid,task_key,attempt,status,payload) VALUES(?,?,?,?,?,?,?)",
                id, repo.repositoryId(), rev.iid(), task, attempt, "QUEUED", db.encode(run));
        return run;
    }

    private static void requireBranch(Repo repo, String branch) {
        if (!repo.targetBranches().contains(branch)) throw Problem.missing();
    }

    private static Map<String, Object> accepted(Map<String, Object> run) {
        return map("runId", run.get("runId"), "status", run.get("status"), "headSha", run.get("headSha"));
    }

    Map<String, Object> mr(String repo, long iid) {
        return db.one("SELECT payload FROM mr WHERE repo=? AND iid=?", repo, iid);
    }
    List<Map<String, Object>> mrs(String repo) {
        var mrs = db.many("SELECT payload FROM mr WHERE repo=? ORDER BY iid", repo);
        for (var mr : mrs) {
            String id = str(mr, "currentRunId");
            if (id != null) mr.put("status", run(id).get("status"));
            else if (Boolean.FALSE.equals(mr.get("active"))) mr.put("status", "HISTORICAL");
        }
        return mrs;
    }
    private void saveMr(Map<String, Object> mr) {
        db.update("MERGE INTO mr KEY(repo,iid) VALUES(?,?,?)", mr.get("repositoryId"), mr.get("mrIid"), db.encode(mr));
    }
    Map<String, Object> run(String id) {
        var run = db.one("SELECT payload FROM runs WHERE id=?", id);
        if (run == null) throw Problem.missing();
        return run;
    }
    List<Map<String, Object>> listRuns(String repo, long iid) {
        if (mr(repo, iid) == null) throw Problem.missing();
        return db.many("SELECT payload FROM runs WHERE repo=? AND iid=? ORDER BY seq DESC", repo, iid);
    }
    List<Map<String, Object>> listBranchRuns(Repo repo, String branch) {
        requireBranch(repo, branch);
        return db.many("SELECT payload FROM runs WHERE repo=? AND iid=? ORDER BY seq DESC", repo.repositoryId(), BRANCH_RUN_IID)
                .stream().filter(run -> branch.equals(run.get("targetBranch"))).toList();
    }
    private void saveRun(Map<String, Object> run) {
        db.update("UPDATE runs SET status=?,payload=? WHERE id=?", run.get("status"), db.encode(run), run.get("runId"));
    }
    private boolean isCurrent(Map<String, Object> run) {
        if (run.get("mrIid") == null) return true;
        var mr = mr(str(run, "repositoryId"), number(run, "mrIid"));
        return mr != null && Boolean.TRUE.equals(mr.get("active")) && Objects.equals(mr.get("currentRunId"), run.get("runId"));
    }

    List<Map<String, Object>> findings(String repo, long iid) {
        return db.many("SELECT payload FROM findings WHERE repo=? AND iid=? ORDER BY id", repo, iid);
    }
    List<Map<String, Object>> findings(String repo) {
        return db.many("SELECT payload FROM findings WHERE repo=? ORDER BY id", repo);
    }
    Map<String, Object> finding(String id) {
        var finding = db.one("SELECT payload FROM findings WHERE id=?", id);
        if (finding == null) throw Problem.missing();
        return finding;
    }
    List<Map<String, Object>> history(String id) {
        return db.many("SELECT payload FROM finding_history WHERE finding_id=? ORDER BY seq", id);
    }
    void saveFinding(Map<String, Object> finding) {
        db.update("MERGE INTO findings KEY(id) VALUES(?,?,?,?,?,?,?)", finding.get("findingId"), finding.get("repositoryId"),
                finding.get("mrIid"), finding.get("identityKey"), finding.get("assigneeId"), finding.get("assignmentStatus"), db.encode(finding));
    }
    void history(Map<String, Object> finding, String action, String actor, String note, Object from, Object oldAssignee,
                 Map<String, Object> run) {
        var history = map("action", action, "actorName", actor, "note", note, "fromStatus", from,
                "toStatus", finding.get("status"), "oldAssigneeId", oldAssignee, "newAssigneeId", finding.get("assigneeId"),
                "runId", run.get("runId"), "snapshotId", run.get("snapshotId"), "headSha", run.get("headSha"), "changedAt", now());
        db.update("INSERT INTO finding_history(finding_id,payload) VALUES(?,?)", finding.get("findingId"), db.encode(history));
    }
    void transition(Map<String, Object> finding, String state, String action, String actor, String note, Map<String, Object> run) {
        Object old = finding.put("status", state);
        finding.put("version", number(finding, "version") + 1);
        saveFinding(finding);
        history(finding, action, actor, note, old, finding.get("assigneeId"), run);
    }

    private void execute(Map<String, Object> run) {
        String repo = str(run, "repositoryId");
        try {
            boolean forMr = run.get("mrIid") != null;
            var prior = forMr ? findings(repo, number(run, "mrIid")) : List.<Map<String, Object>>of();
            var repository = access.repo(repo);
            if (forMr) {
                mirror.ensureMr(repository, number(run, "mrIid"), str(run, "targetBranch"),
                        str(run, "baseSha"), str(run, "headSha"));
            }
            var git = new GitSnapshot(repository.git(), str(run, "baseSha"), str(run, "headSha"));
            var snapshot = rules.snapshot(str(run, "snapshotId"));
            Map<String, String> followPaths = new HashMap<>();
            for (var finding : prior) {
                git.followPath(str(finding, "headSha"), str(finding, "subjectPath"))
                        .ifPresent(path -> followPaths.put(str(finding, "findingId"), path));
            }
            Scan scan = scan(run, git, snapshot, prior, followPaths);
            Map<String, Assignment> assignments = new HashMap<>();
            for (Observed hit : scan.hits) {
                if (forMr && hit.fresh) assignments.put(hit.identity, assign(repo, git, hit));
            }
            complete(run, scan, assignments, followPaths);
        } catch (RuntimeException e) {
            String reason = e instanceof IllegalArgumentException ? e.getMessage() : "审查运行无法完成";
            complete(run, new Scan("FAILED", List.of(), List.of(), Map.of(), Set.of(), reason), Map.of(), Map.of());
        }
    }

    private Scan scan(Map<String, Object> run, GitSnapshot git, Map<String, Object> snapshot, List<Map<String, Object>> prior,
                      Map<String, String> followPaths) {
        var coverage = new ArrayList<Map<String, Object>>();
        var hits = new ArrayList<Observed>();
        var summaries = new LinkedHashMap<String, List<Map<String, Object>>>();
        var executed = new LinkedHashSet<String>();
        var evidenceInputs = objects(run.getOrDefault("evidenceInputs", List.of()));
        List<Module> modules = Rules.modules(snapshot);
        // 分项验证在前，汇总读取本次运行的结果，保持与绑定顺序无关。
        var plans = rules.plans(snapshot, Instant.parse(str(run, "createdAt"))).stream()
                .sorted(Comparator.comparing(plan -> plan.activation() == Rules.Activation.SUMMARY_READY)).toList();
        for (var plan : plans) {
            String rule = str(plan.definition(), "ruleId");
            String module = plan.module().moduleKey();
            var changes = git.changes().stream().filter(c -> module.equals(owner(modules, c.path()))
                    || module.equals(owner(modules, c.oldPath()))).toList();
            var followUp = new LinkedHashSet<String>();
            var paths = new LinkedHashSet<String>();
            for (Change c : changes) {
                if (module.equals(owner(modules, c.path()))) paths.add(c.path());
                else if (module.equals(owner(modules, c.oldPath()))) paths.add(c.oldPath());
            }
            for (var finding : prior) {
                String path = followPaths.get(str(finding, "findingId"));
                if (!rule.equals(finding.get("ruleId")) || !module.equals(finding.get("moduleKey")) || closed(finding)) continue;
                if (path == null || !module.equals(owner(modules, path))) {
                    coverage.add(coverage(plan, path, "NOT_COVERED", path == null
                            ? "无法确认原证据路径的连续性" : "证据路径已离开原模块范围", false));
                    continue;
                }
                followUp.add(path);
            }
            paths.addAll(followUp);
            if (!plan.canTrigger()) {
                String status = paths.isEmpty() ? "NOT_TRIGGERED" : plan.status();
                coverage.add(coverage(plan, null, status, plan.reason(), false));
                continue;
            }
            var input = new Input(git, plan.module(), changes, List.copyOf(paths), followUp, Rules.params(plan.binding()), modules);
            Result result = plan.activation() == Rules.Activation.SUMMARY_READY
                    ? EvidenceRollup.evaluate(plan, input, summaries.getOrDefault("evidenceReviews", List.of()))
                    : evaluate(plan, input, evidenceInputs);
            String fingerprint = fingerprint(plan);
            for (Coverage row : result.coverage()) {
                if (!row.status().equals("NOT_TRIGGERED")) executed.add(rule);
                var entry = coverage(plan, row.path(), row.status(), row.reason(), !"NOT_TRIGGERED".equals(row.status()));
                entry.put("aspect", row.aspect());
                coverage.add(entry);
            }
            var newHits = new ArrayList<>(result.newHits());
            var ordinal = new HashMap<List<String>, Integer>();
            for (Hit hit : result.rawHits()) {
                String path = Objects.toString(hit.details().get("subjectPath"), hit.evidence().get(0).path());
                int index = ordinal.merge(List.of(path, hit.key()), 1, Integer::sum);
                String key = identity(rule, path, hit.key(), index);
                hits.add(new Observed(rule, module, path, key, fingerprint, plan.definition(), plan.binding(), hit, newHits.remove(hit)));
            }
            result.summaries().forEach((key, values) -> summaries.computeIfAbsent(key, ignored -> new ArrayList<>()).addAll(values));
        }
        boolean covered = coverage.stream().anyMatch(c -> Set.of("PASS", "HIT").contains(c.get("status")));
        boolean error = coverage.stream().anyMatch(c -> "ERROR".equals(c.get("status")));
        boolean gap = coverage.stream().anyMatch(c -> "NOT_COVERED".equals(c.get("status")));
        boolean actual = coverage.stream().anyMatch(c -> Boolean.TRUE.equals(c.get("detectorExecuted")) && "NOT_COVERED".equals(c.get("status")));
        String status = error && !covered && !actual ? "FAILED" : error || gap ? "PARTIAL" : "COMPLETE";
        return new Scan(status, coverage, hits, summaries, executed, null);
    }

    private Result evaluate(Rules.Plan plan, Input input, List<Map<String, Object>> reports) {
        if (plan.activation() == Rules.Activation.READY) {
            return safelyEvaluate(() -> plan.detector().scan(input), "检测器执行失败", null);
        }
        var evidenceProfile = EvidenceChecks.find(plan.definition());
        boolean completeModel = evidenceProfile.proofPolicy() == EvidenceChecks.ProofPolicy.COMPLETE_MODEL;
        var source = plan.detector() == null ? null
                : safelyEvaluate(() -> plan.detector().scan(input), "检测器执行失败", "source");
        var evidenceResult = safelyEvaluate(() -> evidence.evaluate(plan, input, reports, completeModel ? source : null),
                "证据验证执行失败", "evidence");
        if (plan.definition().get("detectorId") == null) {
            return evidenceResult;
        }
        if (source == null) {
            var missing = new Coverage(null, input.paths().isEmpty() ? "NOT_TRIGGERED" : "NOT_COVERED",
                    "缺少自动部分指定的检测器版本", "source");
            return merge(new Result(List.of(missing), List.of(), List.of(), Map.of()), evidenceResult);
        }
        String sharedKey = evidenceProfile.scopedHitKey(input.parameters().get("evidenceTarget"));
        String sharedPath = str(input.parameters(), "evidenceSubject");
        var scoped = new Result(source.coverage().stream().map(row -> row.aspect() == null
                ? new Coverage(row.path(), row.status(), row.reason(), "source") : row).toList(),
                source.rawHits().stream().map(hit -> scopeSource(hit, sharedKey, sharedPath)).toList(),
                source.newHits().stream().map(hit -> scopeSource(hit, sharedKey, sharedPath)).toList(), source.summaries());
        if (sharedKey != null && scoped.rawHits().stream().anyMatch(hit -> sharedHit(hit, sharedKey, sharedPath))) {
            evidenceResult.summaries().getOrDefault("evidenceReviews", List.of())
                    .forEach(summary -> summary.put("sourceStatus", "HIT"));
        }
        var combined = merge(scoped, evidenceResult, sharedKey, sharedPath);
        return completeModel ? modelCoverage(combined, sharedPath) : combined;
    }

    /** 固定源码模型和已核验的有效模型均可证明同一个完整 scope。 */
    private static Result modelCoverage(Result result, String path) {
        var rows = result.coverage();
        var reports = result.summaries().getOrDefault("evidenceReviews", List.of());
        var report = reports.isEmpty() ? Map.<String, Object>of() : reports.get(0);
        var facts = object(report.getOrDefault("assessmentFacts", Map.of()));
        boolean hasSource = rows.stream().anyMatch(row -> "source".equals(row.aspect()) && Set.of("PASS", "HIT").contains(row.status()));
        boolean sourceComplete = hasSource && rows.stream().noneMatch(row -> "source".equals(row.aspect()) && "NOT_COVERED".equals(row.status()));
        boolean reportComplete = Boolean.TRUE.equals(facts.get("modelComplete"));
        boolean hasError = rows.stream().anyMatch(row -> "ERROR".equals(row.status()));
        boolean reportConflicts = "NOT_COVERED".equals(report.get("status"))
                && Boolean.TRUE.equals(facts.get("conflictingReports"));
        if (!hasError && !reportConflicts && (sourceComplete || reportComplete)) {
            String reason = sourceComplete ? "已比较固定提交中可完整确认的 Maven 模型" : "由同一激活组合的完整有效模型报告补足";
            var kept = new ArrayList<Coverage>();
            kept.add(new Coverage(path, result.rawHits().isEmpty() ? "PASS" : "HIT", reason, "model"));
            if (reportComplete) {
                kept.add(new Coverage(path, str(report, "status"), str(report, "reason"), "effectiveModel"));
            }
            for (var row : rows) {
                if ("NOT_COVERED".equals(row.status()) && row.aspect() != null && row.aspect().endsWith("Baseline")
                        && !Boolean.TRUE.equals(facts.get("baselineComplete"))) {
                    kept.add(row);
                }
            }
            if (!report.isEmpty()) {
                report.put("scopeProof", sourceComplete ? "SOURCE_MODEL" : "EFFECTIVE_MODEL");
            }
            return new Result(List.copyOf(kept), result.rawHits(), result.newHits(), result.summaries());
        }
        return result;
    }

    private static Result safelyEvaluate(Supplier<Result> evaluation, String message, String aspect) {
        try {
            return evaluation.get();
        } catch (RuntimeException e) {
            return new Result(List.of(new Coverage(null, "ERROR", message, aspect)), List.of(), List.of(), Map.of());
        }
    }

    private static Hit sourceAspect(Hit hit) {
        var details = new LinkedHashMap<>(hit.details());
        details.putIfAbsent("coverageAspect", "source");
        return new Hit(hit.key(), hit.title(), hit.description(), hit.verification(), hit.evidence(), hit.causes(),
                hit.commitSha(), hit.insufficientEvidenceReason(), details);
    }

    private static boolean sharedHit(Hit hit, String key, String path) {
        return hit.key().equals(key) && path.equals(hit.evidence().get(0).path());
    }

    private static Hit scopeSource(Hit hit, String sharedKey, String sharedPath) {
        return sharedHit(hit, sharedKey, sharedPath) ? hit : sourceAspect(hit);
    }

    private static Result merge(Result source, Result evidence) {
        var coverage = new ArrayList<>(source.coverage());
        coverage.addAll(evidence.coverage());
        var raw = new ArrayList<>(source.rawHits());
        raw.addAll(evidence.rawHits());
        var added = new ArrayList<>(source.newHits());
        added.addAll(evidence.newHits());
        var summaries = new LinkedHashMap<String, List<Map<String, Object>>>();
        for (Result result : List.of(source, evidence)) {
            result.summaries().forEach((key, rows) -> summaries.computeIfAbsent(key, ignored -> new ArrayList<>()).addAll(rows));
        }
        return new Result(coverage, raw, added, summaries);
    }

    private static Result merge(Result source, Result evidence, String sharedKey, String sharedPath) {
        var result = merge(source, evidence);
        if (sharedKey == null) {
            return result;
        }
        var code = source.rawHits().stream().filter(hit -> sharedHit(hit, sharedKey, sharedPath)).findFirst();
        var report = evidence.rawHits().stream().filter(hit -> sharedHit(hit, sharedKey, sharedPath)).findFirst();
        if (code.isEmpty() || report.isEmpty()) {
            return result;
        }
        var original = code.get();
        var observed = report.get();
        var details = new LinkedHashMap<>(original.details());
        details.putAll(observed.details());
        var locations = new ArrayList<>(original.evidence());
        locations.addAll(observed.evidence());
        var combined = new Hit(original.key(), original.title(), original.description() + "；" + observed.description(),
                original.verification(), locations, original.causes(), original.commitSha(), null, details);
        var raw = result.rawHits();
        raw.set(raw.indexOf(original), combined);
        raw.remove(observed);
        var added = result.newHits();
        if (added.remove(original) | added.remove(observed)) {
            added.add(combined);
        }
        return result;
    }

    private Map<String, Object> coverage(Rules.Plan p, String path, String status, String reason, boolean detectorExecuted) {
        return map("ruleId", p.definition().get("ruleId"), "ruleVersion", p.definition().get("ruleVersion"),
                "detectorId", p.definition().get("detectorId"), "detectorVersion", p.definition().get("detectorVersion"),
                "moduleKey", p.module().moduleKey(), "path", path, "status", status, "reason", reason,
                "activationStatus", p.activation().name(),
                "detectorExecuted", detectorExecuted,
                "fingerprint", p.binding() == null ? null : fingerprint(p));
    }
    private String fingerprint(Rules.Plan p) {
        return hash(db.encode(List.of(p.definition(), p.module().moduleKey(), p.module().pathPrefix(),
                p.module().stacks().stream().sorted().toList(), canonical(Rules.params(p.binding())))));
    }
    private Object canonical(Object value) {
        if (value instanceof Map<?, ?> m) {
            var result = new TreeMap<String, Object>();
            m.forEach((key, nested) -> result.put(key.toString(), canonical(nested)));
            return result;
        }
        if (value instanceof List<?> list) return list.stream().map(this::canonical).toList();
        return value;
    }
    static String owner(List<Module> modules, String path) {
        return modules.stream().filter(m -> m.contains(path)).max(Comparator.comparingInt(m -> m.pathPrefix().length()))
                .map(Module::moduleKey).orElse("");
    }
    private static String identity(String rule, String path, String key, long ordinal) { return hash(rule + "\n" + path + "\n" + key + "\n" + ordinal); }
    static String hash(String text) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8))); }
        catch (java.security.NoSuchAlgorithmException e) { throw new IllegalStateException(e); }
    }
    static boolean closed(Map<String, Object> finding) { return Set.of("RESOLVED", "DISMISSED").contains(finding.get("status")); }
    private record Assignment(String user, List<String> commits, String reason) {}

    private Assignment assign(String repo, GitSnapshot git, Observed observed) {
        if (!"DEVELOPER".equals(observed.binding.get("recipientRole"))) return new Assignment(null, List.of(), "等待仓库评审人工指派");
        Set<String> commits = new LinkedHashSet<>();
        if (observed.hit.commitSha() != null) commits.add(observed.hit.commitSha());
        boolean unresolved = false;
        for (Evidence cause : observed.hit.causes()) {
            if (!git.head().equals(cause.revision())) continue;
            for (Change change : git.changes()) {
                if (!change.path().equals(cause.path()) || cause.startLine() == null) continue;
                for (int line : change.lines().stream().sorted().toList()) {
                    if (line < cause.startLine() || line > cause.endLine()) continue;
                    String commit = git.commitFor(cause.path(), line);
                    if (commit != null) commits.add(commit);
                    else unresolved = true;
                }
            }
        }
        if (commits.isEmpty() || unresolved) return new Assignment(null, List.copyOf(commits), "无法唯一追溯引入改动的提交");
        var authors = new LinkedHashSet<String>();
        for (String commit : commits) {
            String email = git.email(commit);
            var members = access.members(repo, "DEVELOPER").stream().filter(u -> u.emails().stream().anyMatch(email::equalsIgnoreCase)).toList();
            if (members.size() != 1) return new Assignment(null, List.copyOf(commits), "提交作者未唯一匹配到仓库开发者");
            authors.add(members.get(0).userId());
        }
        return authors.size() == 1 ? new Assignment(authors.iterator().next(), List.copyOf(commits), "引入改动的提交作者已匹配仓库开发者")
                : new Assignment(null, List.copyOf(commits), "引入改动涉及多位开发者");
    }

    private void complete(Map<String, Object> run, Scan scan, Map<String, Assignment> assignments, Map<String, String> followPaths) {
        db.atomic(() -> {
            boolean current = isCurrent(run);
            boolean updateMr = current && run.get("mrIid") != null;
            var dispatches = updateMr && !scan.status.equals("FAILED")
                    ? reconcile(run, scan, assignments, followPaths) : Map.<String, Dispatch>of();
            var raw = scan.hits.stream().map(hit -> hitData(hit, dispatches.get(hit.identity))).toList();
            var additions = scan.hits.stream().filter(Observed::fresh)
                    .map(hit -> hitData(hit, dispatches.get(hit.identity))).toList();
            run.putAll(map("status", current ? scan.status : "SUPERSEDED", "executionStatus", scan.status, "finishedAt", now(),
                    "coverage", scan.coverage, "rawHits", raw, "newHits", additions, "executedRuleCount", scan.executed.size(),
                    "createdFindingCount", dispatches.values().stream().filter(dispatch -> "CREATED".equals(dispatch.disposition)).count(),
                    "reason", scan.reason));
            run.putAll(scan.summaries);
            if (graphs.applies(run)) run.put("graphImpact", map("status", "PENDING"));
            // 先标 PENDING 再落库：页面在 AI 完成前就能显示“生成中”；
            // 模型调用本身在事务提交后由 InterfaceAlertsReady 事件异步触发。
            if (aiConfig.enabled()) markAiPending(run);
            saveRun(run);
            if (updateMr) {
                var mr = mr(str(run, "repositoryId"), number(run, "mrIid"));
                mr.put("status", scan.status);
                if (!scan.status.equals("FAILED")) mr.put("lastCompletedRunId", run.get("runId"));
                saveMr(mr);
            }
            return null;
        });
        if (graphPending(run)) {
            graphs.submit(run, result -> db.atomic(() -> {
                // Reload to preserve AI and MR updates committed during extraction.
                var latest = run(str(run, "runId"));
                if (graphPending(latest)) {
                    latest.put("graphImpact", result);
                    saveRun(latest);
                }
                return null;
            }));
        }
        if (aiConfig.enabled() && hasPendingAi(run)) {
            events.publishEvent(new InterfaceAlertsReady(str(run, "runId")));
        }
    }

    private static boolean graphPending(Map<String, Object> run) {
        return run.get("graphImpact") instanceof Map<?, ?> graph && "PENDING".equals(graph.get("status"));
    }

    /**
     * AI 参与的核心判断点：决定本条运行里哪些预警交给模型解读。
     *
     * 只处理接口预警，并且必须同时满足：
     * 1. 基线和待审版本都能取到源码；新增/删除符号或解析失败没有前后对照，不能交给模型猜。
     * 2. 方法级监控天然有方法体；类级监控只有在字段或注解确有变化时才值得调用模型，
     *    否则会给每条“字段没变”的类级预警都跑一次模型，成本和噪音都不划算。
     *
     * 这里只写 PENDING，不调用模型。模型调用在事务提交后由 InterfaceAlertsReady 事件触发，
     * 状态机为 PENDING -> RUNNING -> READY / FAILED；失败时页面保留确定性事实。
     * 这样 AI 慢或不可用都不会阻塞运行落库和审查主流程。
     */
    private static void markAiPending(Map<String, Object> run) {
        Object raw = run.get("interfaceAlerts");
        if (!(raw instanceof List<?> list)) return;
        for (Object item : list) {
            if (!(item instanceof Map<?, ?> map)) continue;
            @SuppressWarnings("unchecked") var alert = (Map<String, Object>) map;
            if (!(alert.get("beforeText") instanceof String before) || before.isBlank()) continue;
            if (!(alert.get("afterText") instanceof String after) || after.isBlank()) continue;
            String symbol = alert.get("symbol") instanceof String value ? value : "";
            boolean method = symbol.contains("#");
            boolean modelChanged = hasItems(alert.get("fields")) || hasItems(alert.get("fieldAnnotations"))
                    || hasItems(alert.get("methodChanges"));
            if (method || modelChanged) alert.put("aiStatus", "PENDING");
        }
    }

    private static boolean hasItems(Object raw) {
        return raw instanceof List<?> list && !list.isEmpty();
    }

    /** 事务提交后判断是否还有待解读的预警，避免向异步队列投递空任务。 */
    private static boolean hasPendingAi(Map<String, Object> run) {
        Object raw = run.get("interfaceAlerts");
        if (!(raw instanceof List<?> list)) return false;
        for (Object item : list) {
            if (item instanceof Map<?, ?> map && "PENDING".equals(map.get("aiStatus"))) return true;
        }
        return false;
    }

    /** AI 服务按单条预警回写状态和结果；只改 interfaceAlerts，不动 finding。 */
    synchronized void updateAlertAi(String runId, int index, Map<String, Object> fields) {
        db.atomic(() -> {
            var run = db.one("SELECT payload FROM runs WHERE id=?", runId);
            if (run == null) return null;
            Object raw = run.get("interfaceAlerts");
            if (!(raw instanceof List<?> list) || index < 0 || index >= list.size()) return null;
            if (list.get(index) instanceof Map<?, ?> item) {
                @SuppressWarnings("unchecked") var alert = (Map<String, Object>) item;
                alert.putAll(fields);
            }
            saveRun(run);
            return null;
        });
    }

    /** 服务重启后，把没跑完的 AI 状态标为失败，避免页面永久停在“生成中”。 */
    synchronized void failStaleAi() {
        db.atomic(() -> {
            for (var run : db.many("SELECT payload FROM runs ORDER BY seq DESC FETCH FIRST 200 ROWS ONLY")) {
                Object raw = run.get("interfaceAlerts");
                if (!(raw instanceof List<?> list)) continue;
                boolean changed = false;
                for (Object item : list) {
                    if (!(item instanceof Map<?, ?> map)) continue;
                    Object status = map.get("aiStatus");
                    if ("PENDING".equals(status) || "RUNNING".equals(status)) {
                        @SuppressWarnings("unchecked") var alert = (Map<String, Object>) map;
                        alert.put("aiStatus", "FAILED");
                        alert.put("aiError", "服务重启，AI 解读未完成");
                        alert.put("aiFinishedAt", now());
                        changed = true;
                    }
                }
                if (changed) saveRun(run);
            }
            return null;
        });
    }

    private record Dispatch(String findingId, String disposition) { }

    private Map<String, Object> hitData(Observed o, Dispatch dispatch) {
        return map("ruleId", o.rule, "moduleKey", o.module, "subjectPath", o.path, "identity", o.identity,
                "title", o.hit.title(), "description", o.hit.description(), "verification", o.hit.verification(),
                "evidence", o.hit.evidence(), "causes", o.hit.causes(), "details", o.hit.details(),
                "relatedRules", rules.relatedRules(o.rule, o.definition),
                "findingId", dispatch == null ? null : dispatch.findingId,
                "findingDisposition", dispatch == null ? "NOT_DISPATCHED" : dispatch.disposition,
                "insufficientEvidenceReason", o.hit.insufficientEvidenceReason(), "commitSha", o.hit.commitSha());
    }

    private Map<String, Dispatch> reconcile(Map<String, Object> run, Scan scan, Map<String, Assignment> assignments,
                                            Map<String, String> followPaths) {
        var byIdentity = new LinkedHashMap<String, Map<String, Object>>();
        var dispatches = new HashMap<String, Dispatch>();
        for (var f : findings(str(run, "repositoryId"), number(run, "mrIid"))) byIdentity.put(str(f, "identityKey"), f);
        var observed = new HashSet<String>();
        var ordinals = new HashMap<List<String>, Integer>();
        for (Observed o : scan.hits) {
            int ordinal = ordinals.merge(List.of(o.rule, o.path, o.hit.key()), 1, Integer::sum);
            var existing = byIdentity.get(o.identity);
            if (existing == null) {
                existing = byIdentity.values().stream().filter(f -> o.rule.equals(f.get("ruleId"))
                        && o.hit.key().equals(f.get("semanticKey")) && ordinal == number(f, "occurrence")
                        && o.path.equals(followPaths.get(str(f, "findingId")))).findFirst().orElse(null);
            }
            if (existing != null) {
                String id = str(existing, "findingId");
                observed.add(id);
                dispatches.put(o.identity, new Dispatch(id, "EXISTING"));
                if ("DISMISSED".equals(existing.get("status")) || !o.fingerprint.equals(existing.get("ruleFingerprint"))) continue;
                if ("RESOLVED".equals(existing.get("status")) && (!o.fresh
                        || Objects.equals(existing.get("resolvedHeadSha"), run.get("headSha")))) continue;
                String before = str(existing, "status");
                String next = "STATIC".equals(existing.get("source")) ? "OPEN" : "NEEDS_VERIFICATION";
                updateEvidence(existing, o, run);
                existing.put("status", next);
                existing.put("version", number(existing, "version") + 1);
                saveFinding(existing);
                history(existing, "HIT_RECONFIRMED", "system", "当前提交仍命中", before, existing.get("assigneeId"), run);
                if ("RESOLVED".equals(before)) {
                    dispatches.put(o.identity, new Dispatch(id, "REOPENED"));
                }
            } else if (o.fresh) {
                String id = createFinding(run, o, ordinal, assignments.get(o.identity));
                dispatches.put(o.identity, new Dispatch(id, "CREATED"));
            }
        }
        for (var finding : byIdentity.values()) {
            if (closed(finding) || observed.contains(str(finding, "findingId")) || !"STATIC".equals(finding.get("source"))) continue;
            String path = followPaths.get(str(finding, "findingId"));
            if (path == null) continue;
            var details = object(finding.get("details"));
            Object aspect = details.getOrDefault("requiredCoverageAspect", details.get("coverageAspect"));
            var relevant = scan.coverage.stream().filter(c -> Objects.equals(c.get("ruleId"), finding.get("ruleId"))
                    && Objects.equals(c.get("moduleKey"), finding.get("moduleKey"))
                    && (aspect == null || c.get("aspect") == null || aspect.equals(c.get("aspect")))
                    && (c.get("path") == null || path.equals(c.get("path")))).toList();
            boolean complete = relevant.stream().anyMatch(c -> path.equals(c.get("path")) && Set.of("PASS", "HIT").contains(c.get("status"))
                    && Objects.equals(c.get("fingerprint"), finding.get("ruleFingerprint")))
                    && relevant.stream().noneMatch(c -> Set.of("NOT_TRIGGERED", "NOT_COVERED", "ERROR").contains(c.get("status")));
            if (complete) {
                finding.putAll(map("resolvedRunId", run.get("runId"), "resolvedHeadSha", run.get("headSha"),
                        "resolvedSnapshotId", run.get("snapshotId"), "feedbackPending", false));
                transition(finding, "RESOLVED", "RECHECK_RESOLVED", "system", "原规则和问题范围已覆盖，当前提交不再命中", run);
            }
        }
        return dispatches;
    }

    private String createFinding(Map<String, Object> run, Observed o, int ordinal, Assignment a) {
        String source = Objects.toString(o.definition.get("source"), "STATIC");
        String status = "STATIC".equals(source) ? "OPEN" : "NEEDS_VERIFICATION";
        var finding = map("findingId", id("finding"), "repositoryId", run.get("repositoryId"), "mrIid", run.get("mrIid"),
                "sourceBranch", run.get("sourceBranch"), "targetBranch", run.get("targetBranch"), "mrUrl", run.get("mrUrl"),
                "ruleIds", List.of(o.rule), "ruleId", o.rule, "ruleVersion", o.definition.get("ruleVersion"),
                "ruleFingerprint", o.fingerprint, "detectorId", o.definition.get("detectorId"), "detectorVersion", o.definition.get("detectorVersion"),
                "moduleKey", o.module, "recipientRole", o.binding.get("recipientRole"), "firstSnapshotId", run.get("snapshotId"),
                "identityKey", o.identity, "semanticKey", o.hit.key(), "occurrence", ordinal,
                "source", source, "severity", o.definition.get("severity"), "status", status, "version", 1, "feedbackPending", false,
                "assigneeId", a.user, "assignmentStatus", a.user == null ? "PENDING" : "ASSIGNED", "assignmentReason", a.reason,
                "assignmentCommitSha", a.commits.isEmpty() ? null : a.commits.get(0), "assignmentCommitShas", a.commits);
        updateEvidence(finding, o, run);
        saveFinding(finding);
        history(finding, a.user == null ? "DISCOVERED" : "AUTO_ASSIGNED", "system", a.reason, null, null, run);
        return str(finding, "findingId");
    }
    private void updateEvidence(Map<String, Object> finding, Observed o, Map<String, Object> run) {
        var details = new LinkedHashMap<>(o.hit.details());
        var previous = object(finding.getOrDefault("details", Map.of()));
        if (previous.get("requiredCoverageAspect") != null) {
            details.putIfAbsent("requiredCoverageAspect", previous.get("requiredCoverageAspect"));
        }
        finding.putAll(map("subjectPath", o.path, "headSha", run.get("headSha"), "runId", run.get("runId"),
                "snapshotId", run.get("snapshotId"), "title", o.hit.title(), "description", o.hit.description(),
                "impact", o.definition.get("decision"), "verification", o.hit.verification(), "evidence", o.hit.evidence(),
                "details", details, "insufficientEvidenceReason", o.hit.insufficientEvidenceReason()));
    }
}
