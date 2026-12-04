package com.procheck.cloud;

import com.procheck.cloud.Access.Repo;
import com.procheck.cloud.Access.User;
import com.procheck.engine.JavaCatchSites;
import com.procheck.engine.MavenLibraryVersion;
import com.procheck.engine.Review;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.procheck.engine.Review.Output;
import com.procheck.engine.Review.Result;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;

import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.*;

/** 保存有权限的证据来源，并在运行入队时固定可复查的报告引用。 */
@Component
final class EvidenceReports {
    private final Datastore db;
    private final Access access;
    private final Rules rules;

    EvidenceReports(Datastore db, Access access, Rules rules) {
        this.db = db;
        this.access = access;
        this.rules = rules;
    }

    Map<String, Object> submit(User actor, Repo repo, Map<String, Object> request) {
        String ruleId = text(request, "ruleId");
        String version = text(request, "ruleVersion");
        var definition = rules.evidenceDefinition(ruleId, version);
        var profile = EvidenceChecks.find(definition);
        access.require(actor, repo.repositoryId(), "ADMIN", profile.submitRole());
        String module = text(request, "moduleKey");
        String head = commit(request, "headSha");
        String comparisonBase = profile.paired() ? commit(request, "comparisonBaseSha") : null;
        String subject = text(request, "subjectPath");
        String environment = text(request, "environment");
        if (!module.equals(Runs.owner(repo.modules(), subject))) {
            throw Problem.bad("证据路径不属于登记的模块");
        }
        if (!Rules.relativePath(subject)) {
            throw Problem.bad("证据路径必须是仓库相对文件路径");
        }
        Instant collectedAt = instant(request, "collectedAt");
        Instant validUntil = request.get("validUntil") == null ? null : instant(request, "validUntil");
        if (collectedAt.isAfter(Instant.now()) || (validUntil != null && !validUntil.isAfter(collectedAt))) {
            throw Problem.bad("证据采集时间或有效期限无效");
        }
        if (("ENVIRONMENT".equals(profile.kind()) || Boolean.TRUE.equals(definition.get("evidenceRequiresValidUntil")))
                && validUntil == null) {
            throw Problem.bad("环境证据需要有效期限");
        }
        Map<String, Object> material = object(request.get("material"));
        if (db.encode(material).length() > 32_768) {
            throw Problem.bad("证据材料过长");
        }
        var assessment = profile.check().assess(material);
        if (assessment.facts().containsKey("subjectPath") && !subject.equals(assessment.facts().get("subjectPath"))) {
            throw Problem.bad("报告对象与证据路径不一致");
        }
        if (assessment.needsAdmin()) {
            access.require(actor, repo.repositoryId(), "ADMIN");
        }
        String target = text(material, profile.targetField());
        String comparisonGroup = "TEST".equals(profile.kind()) ? Runs.hash(db.encode(
                List.of(text(material, "scenario"), text(material, "inputBoundary"), text(material, "assertion")))) : target;
        var record = map("evidenceId", id("evidence"), "repositoryId", repo.repositoryId(), "ruleId", ruleId,
                "ruleVersion", version, "profile", definition.get("evidenceProfile"), "kind", profile.kind(),
                "moduleKey", module, "headSha", head, "environment", environment, "subjectPath", subject,
                "target", target, "comparisonGroup", comparisonGroup,
                "sourceRef", text(request, "sourceRef"), "collectedAt", collectedAt.toString(),
                "validUntil", validUntil == null ? null : validUntil.toString(),
                "submittedBy", actor.userId(), "submittedAt", now(),
                "status", assessment.status(), "reason", assessment.reason(), "material", material);
        if (comparisonBase != null) {
            record.put("comparisonBaseSha", comparisonBase);
        }
        if (!assessment.facts().isEmpty()) {
            record.put("assessmentFacts", assessment.facts());
        }
        return db.atomic(() -> {
            db.update("INSERT INTO review_evidence(id,repo,head_sha,payload) VALUES(?,?,?,?)",
                    record.get("evidenceId"), repo.repositoryId(), head, db.encode(record));
            return record;
        });
    }

    Map<String, Object> read(User actor, Repo repo, String evidenceId) {
        var record = db.one("SELECT payload FROM review_evidence WHERE repo=? AND id=?", repo.repositoryId(), evidenceId);
        if (record == null) {
            throw Problem.missing();
        }
        if (!actor.userId().equals(record.get("submittedBy")) && !access.reviewer(actor, repo.repositoryId())) {
            throw Problem.forbidden();
        }
        return record;
    }

    static String bindingError(Map<String, Object> parameters) {
        if (!Rules.relativePath(parameters.get("evidenceSubject"))) {
            return "证据对象必须是仓库相对文件路径";
        }
        for (String field : List.of("evidenceSubject", "evidenceEnvironment", "evidenceTarget")) {
            String value = str(parameters, field);
            if (value == null || value.length() > 2048 || !value.equals(value.strip())) {
                return "无效的证据参数 " + field;
            }
        }
        return null;
    }

    private static Instant instant(Map<String, Object> request, String key) {
        try {
            return Instant.parse(text(request, key));
        } catch (DateTimeParseException e) {
            throw Problem.bad("证据时间字段必须使用 ISO-8601 时间 " + key);
        }
    }

    private static String commit(Map<String, Object> request, String key) {
        try {
            return GitSnapshot.requireSha(text(request, key));
        } catch (IllegalArgumentException e) {
            throw Problem.bad("证据字段需要完整的提交 SHA " + key);
        }
    }

    List<Map<String, Object>> freeze(String repo, String base, String head, List<Rules.Plan> plans, Instant time) {
        var evidencePlans = plans.stream().filter(p -> p.activation() == Rules.Activation.EVIDENCE_READY).toList();
        if (evidencePlans.isEmpty()) {
            return List.of();
        }
        return db.many("SELECT payload FROM review_evidence WHERE repo=? AND head_sha IN (?,?) ORDER BY seq", repo, base, head)
                .stream().filter(report -> evidencePlans.stream().anyMatch(p -> matches(report, p))
                        && (report.get("comparisonBaseSha") == null
                            || Objects.equals(report.get("headSha"), head) && Objects.equals(report.get("comparisonBaseSha"), base)))
                .map(report -> {
                    report.remove("material");
                    String until = str(report, "validUntil");
                    report.put("validAtEnqueue", until == null || time.isBefore(Instant.parse(until)));
                    return report;
                }).toList();
    }

    private static boolean matches(Map<String, Object> report, Rules.Plan plan) {
        var parameters = Rules.params(plan.binding());
        return Objects.equals(report.get("ruleId"), plan.definition().get("ruleId"))
                && Objects.equals(report.get("ruleVersion"), plan.definition().get("ruleVersion"))
                && Objects.equals(report.get("profile"), plan.definition().get("evidenceProfile"))
                && Objects.equals(report.get("moduleKey"), plan.module().moduleKey())
                && Objects.equals(report.get("environment"), parameters.get("evidenceEnvironment"))
                && Objects.equals(report.get("target"), parameters.get("evidenceTarget"))
                && Objects.equals(report.get("subjectPath"), parameters.get("evidenceSubject"));
    }

    Result evaluate(Rules.Plan plan, Input input, List<Map<String, Object>> frozen) {
        return evaluate(plan, input, frozen, null);
    }

    Result evaluate(Rules.Plan plan, Input input, List<Map<String, Object>> frozen, Result sourceResult) {
        var out = new Output();
        String subject = str(input.parameters(), "evidenceSubject");
        var profile = EvidenceChecks.find(plan.definition());
        var headReports = reports(frozen, plan, input.git().head());
        boolean sourceTriggered = sourceResult != null && sourceResult.coverage().stream().anyMatch(row ->
                subject.equals(row.path()) && !"NOT_TRIGGERED".equals(row.status()));
        if ((sourceResult == null ? input.paths().isEmpty() : !sourceTriggered) && headReports.isEmpty()) {
            out.mark(subject, "NOT_TRIGGERED", "关联范围没有改动或证据", "evidence");
            return out.result();
        }
        if (!input.owns(subject)) {
            out.mark(subject, "NOT_COVERED", "证据对象不在已发布模块内", "evidence");
            return out.result();
        }
        var source = input.git().read(input.git().head(), subject);
        if (source.isEmpty()) {
            out.mark(subject, "NOT_COVERED", "待审提交中找不到证据对象", "evidence");
            return out.result();
        }
        boolean paired = profile.paired();
        String subjectKind = str(plan.definition(), "evidenceSubjectKind");
        var baseReports = reports(frozen, plan, input.git().base());
        var base = "MAVEN_LIBRARY_POM".equals(subjectKind) && !baseReports.isEmpty()
                ? checkLibraryCoordinate(baseReports, input.git().read(input.git().base(), input.previousPath(subject)).orElse(null))
                : baseReports;
        var head = profile.proofPolicy() == EvidenceChecks.ProofPolicy.COMPLETE_MODEL
                ? checkModelPaths(headReports, input, sourceResult)
                : switch (Objects.toString(subjectKind, "")) {
                    case "MAVEN_RELEASE_POM" -> checkReleaseVersions(headReports, input, subject, source.get());
                    case "MAVEN_LIBRARY_POM" -> checkLibraryCoordinate(headReports, source.get());
                    default -> headReports;
                };
        boolean catchReview = "JAVA_CATCH_BODY".equals(subjectKind);
        String target = str(input.parameters(), "evidenceTarget");
        var site = catchReview ? JavaCatchSites.find(input.git().head(), subject, source.get(), target)
                : Optional.<JavaCatchSites.Site>empty();
        var baseline = base.stream().filter(report -> head.stream().anyMatch(current -> Boolean.TRUE.equals(current.get("validAtEnqueue"))
                && "HIT".equals(current.get("status")) && Objects.equals(current.get("comparisonGroup"), report.get("comparisonGroup")))).toList();
        var after = assess(head);
        if (catchReview) {
            if (site.isEmpty()) {
                after = new EvidenceChecks.Verdict("NOT_COVERED", "无法在待审提交唯一定位已绑定的 catch");
            } else if (site.get().empty()) {
                after = new EvidenceChecks.Verdict("NOT_TRIGGERED", "空 catch 由项目规约 CR-08 核对");
            }
        }
        if ("MAVEN_RELEASE_POM".equals(subjectKind) && MavenLibraryVersion.target(target).firstRelease()) {
            after = new EvidenceChecks.Verdict("NOT_TRIGGERED", "首次发布的版本由登记的发布 POM 核验");
        }
        out.mark(subject, after.status(), after.reason(), "evidence");
        var summary = map("ruleId", plan.definition().get("ruleId"), "ruleVersion", plan.definition().get("ruleVersion"),
                        "moduleKey", input.module().moduleKey(),
                        "path", subject, "environment", input.parameters().get("evidenceEnvironment"),
                        "target", input.parameters().get("evidenceTarget"),
                        "status", after.status(), "reason", after.reason(),
                        "baselineEvidenceIds", evidenceIds(base), "headEvidenceIds", evidenceIds(head));
        if (paired) {
            summary.put("comparisonBaseSha", input.git().base());
        }
        if (!after.facts().isEmpty()) {
            summary.put("assessmentFacts", after.facts());
        }
        site.ifPresent(catchSite -> summary.put("sourceLocation", catchSite.location()));
        out.summaries.computeIfAbsent("evidenceReviews", ignored -> new java.util.ArrayList<>()).add(summary);
        if ("HIT".equals(after.status())) {
            String sharedKey = profile.scopedHitKey(summary.get("target"));
            var location = site.map(JavaCatchSites.Site::location).orElseGet(() ->
                    Review.evidence(input.git().head(), subject, source.get(), 1, 1, sharedKey == null ? null : target));
            var details = map("evidenceIds", evidenceIds(head));
            details.putAll(after.facts());
            if (profile.proofPolicy() == EvidenceChecks.ProofPolicy.COMPLETE_MODEL) {
                details.put("requiredCoverageAspect", "effectiveModel");
            }
            if (sharedKey == null) {
                details.put("coverageAspect", "evidence");
            }
            var hit = new Hit(sharedKey == null ? "evidence:" + plan.definition().get("evidenceProfile") : sharedKey,
                    str(plan.definition(), "title"), after.reason(), str(plan.definition(), "verification"),
                    List.of(location), List.of(), null, null, details);
            out.raw.add(hit);
            var before = assess(baseline);
            boolean addedCatch = catchReview && input.git().read(input.git().base(), input.previousPath(subject))
                    .map(text -> JavaCatchSites.find(input.git().base(), input.previousPath(subject), text, target)
                            .map(JavaCatchSites.Site::empty).orElse(false)).orElse(false);
            if (after.facts().containsKey("newViolation")) {
                if (Boolean.TRUE.equals(after.facts().get("newViolation"))) {
                    out.added.add(hit);
                } else if (!Boolean.TRUE.equals(after.facts().get("baselineComplete"))) {
                    out.mark(subject, "NOT_COVERED", "缺少完整的基准证据，无法确认新增或扩大", "evidenceBaseline");
                }
            } else if (paired || addedCatch || "PASS".equals(before.status()) || !input.git().paths(input.git().base()).contains(subject)) {
                out.added.add(hit);
            } else if (!"HIT".equals(before.status())) {
                out.mark(subject, "NOT_COVERED", "缺少可比较的基准证据，无法确认是否新增", "evidenceBaseline");
            }
        }
        return out.result();
    }

    /** 有效模型列出的 POM 必须存在于相应提交，并包含已知的 reactor 成员。 */
    private static List<Map<String, Object>> checkModelPaths(List<Map<String, Object>> reports, Input input, Result source) {
        if (reports.isEmpty()) {
            return reports;
        }
        var base = new java.util.HashSet<>(input.git().paths(input.git().base()));
        var head = new java.util.HashSet<>(input.git().paths(input.git().head()));
        var scope = source == null ? List.<Map<String, Object>>of()
                : source.summaries().getOrDefault("effectiveModelScope", List.of());
        var required = scope.isEmpty() ? Map.<String, Object>of() : scope.get(0);
        return reports.stream().map(report -> {
            var facts = object(report.get("assessmentFacts"));
            var basePaths = (List<?>) facts.get("baselinePaths");
            var headPaths = (List<?>) facts.get("currentPaths");
            if (base.containsAll(basePaths) && head.containsAll(headPaths)
                    && basePaths.containsAll((List<?>) required.getOrDefault("baselineRequiredPaths", List.of()))
                    && headPaths.containsAll((List<?>) required.getOrDefault("currentRequiredPaths", List.of()))) {
                return report;
            }
            return uncovered(report, "报告中的 POM 清单与固定提交及已知 reactor 子模块不一致");
        }).toList();
    }

    private static List<Map<String, Object>> checkReleaseVersions(List<Map<String, Object>> reports, Input input,
                                                                 String subject, String currentSource) {
        if (reports.isEmpty()) {
            return reports;
        }
        var head = MavenLibraryVersion.read(currentSource);
        var base = input.git().read(input.git().base(), input.previousPath(subject)).map(MavenLibraryVersion::read);
        return reports.stream().map(report -> {
            var facts = object(report.get("assessmentFacts"));
            if (Objects.equals(head.coordinate(), facts.get("releaseCoordinate"))
                    && Objects.equals(head.version(), facts.get("headVersion"))
                    && (!facts.containsKey("baseVersion") || base.filter(model -> Objects.equals(model.coordinate(), head.coordinate())
                            && Objects.equals(model.version(), facts.get("baseVersion"))).isPresent())) {
                return report;
            }
            return uncovered(report, "报告制品坐标或版本与两侧固定发布 POM 不一致");
        }).toList();
    }

    private static Map<String, Object> uncovered(Map<String, Object> report, String reason) {
        var invalid = new java.util.LinkedHashMap<>(report);
        invalid.put("status", "NOT_COVERED");
        invalid.put("reason", reason);
        invalid.remove("assessmentFacts");
        return invalid;
    }

    private static List<Map<String, Object>> checkLibraryCoordinate(List<Map<String, Object>> reports, String source) {
        if (reports.isEmpty()) {
            return reports;
        }
        String coordinate = source == null ? null : MavenLibraryVersion.read(source).coordinate();
        return reports.stream().map(report -> Objects.equals(coordinate, report.get("target")) ? report
                : uncovered(report, "报告二方库坐标与固定提交的 POM 不一致")).toList();
    }

    private static List<Map<String, Object>> reports(List<Map<String, Object>> frozen, Rules.Plan plan, String revision) {
        return frozen.stream().filter(report -> revision.equals(report.get("headSha")) && matches(report, plan)).toList();
    }

    private static List<String> evidenceIds(List<Map<String, Object>> reports) {
        return reports.stream().map(report -> str(report, "evidenceId")).toList();
    }

    private static EvidenceChecks.Verdict assess(List<Map<String, Object>> reports) {
        if (reports.isEmpty()) {
            return new EvidenceChecks.Verdict("NOT_COVERED", "缺少与规则版本、目标提交、模块和环境一致的证据");
        }
        var current = reports.stream().filter(report -> Boolean.TRUE.equals(report.get("validAtEnqueue"))).toList();
        if (current.isEmpty()) {
            return new EvidenceChecks.Verdict("NOT_COVERED", "匹配的证据已失效");
        }
        var definitive = current.stream().filter(report -> !"NOT_COVERED".equals(report.get("status"))).toList();
        var completeComparisons = definitive.stream().filter(report -> {
            var facts = object(report.getOrDefault("assessmentFacts", Map.of()));
            return Boolean.TRUE.equals(facts.get("modelComplete")) && Boolean.TRUE.equals(facts.get("baselineComplete"));
        }).toList();
        if (definitive.stream().map(report -> str(report, "status")).distinct().count() > 1
                || completeComparisons.stream().map(report -> object(report.get("assessmentFacts")).get("modelIdentity"))
                        .distinct().count() > 1) {
            return new EvidenceChecks.Verdict("NOT_COVERED", "多个有效证据的结论冲突，需要复核", false,
                    Map.of("conflictingReports", true));
        }
        var comparable = !completeComparisons.isEmpty() ? completeComparisons : definitive.isEmpty() ? current : definitive;
        var latest = comparable.get(comparable.size() - 1);
        return new EvidenceChecks.Verdict(str(latest, "status"), str(latest, "reason"), false,
                object(latest.getOrDefault("assessmentFacts", Map.of())));
    }
}
