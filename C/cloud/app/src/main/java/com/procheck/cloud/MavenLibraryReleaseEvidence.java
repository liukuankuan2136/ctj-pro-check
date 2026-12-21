package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;
import com.procheck.engine.MavenLibraryVersion;

import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.map;
import static com.procheck.cloud.Values.object;
import static com.procheck.cloud.Values.objects;

/** 把公开 API 差异、旧消费者回归和发布说明转换为版本段位的可核验结论。 */
final class MavenLibraryReleaseEvidence {
    private MavenLibraryReleaseEvidence() {}

    static Verdict assess(Map<String, Object> material) {
        text(material, "jobId");
        text(material, "artifact");
        text(material, "releaseNotesRef");
        text(material, "releaseHistoryRef");
        MavenLibraryVersion.Target target;
        try {
            target = MavenLibraryVersion.target(text(material, "releaseTarget"));
        } catch (IllegalArgumentException e) {
            throw Problem.bad(e.getMessage());
        }
        var current = object(material.get("current"));
        String headVersion = text(current, "version");
        var facts = map("releaseCoordinate", target.coordinate(), "headVersion", headVersion);
        if (target.firstRelease()) {
            return new Verdict("NOT_TRIGGERED", "首次发布的 1.0.0 由发布 POM 检查", false, facts);
        }
        text(material, "previousArtifactRef");
        var baseline = object(material.get("baseline"));
        String baseVersion = text(baseline, "version");
        facts.put("baseVersion", baseVersion);
        if (!MavenLibraryVersion.valid(headVersion)) {
            return new Verdict("NOT_TRIGGERED", "版本格式由发布 POM 检查", false, facts);
        }
        var after = compare(current, target.previousRelease());
        var before = baseVersion.equals(target.previousRelease()) && flag(baseline, "matchesPublishedArtifact")
                ? new Verdict("PASS", "基准与已发布制品相同") : compare(baseline, target.previousRelease());
        facts.put("baselineComplete", Set.of("PASS", "HIT").contains(before.status()));
        facts.put("newViolation", "HIT".equals(after.status()) && "PASS".equals(before.status()));
        facts.putAll(after.facts());
        return new Verdict(after.status(), after.reason(), false, facts);
    }

    private static Verdict compare(Map<String, Object> side, String previous) {
        String version = text(side, "version");
        if (!MavenLibraryVersion.valid(version)) {
            return new Verdict("NOT_COVERED", "发布版本无法比较");
        }
        if (!flag(side, "impactComplete")) {
            return new Verdict("NOT_COVERED", "缺少覆盖公开 API、架构和功能范围的发布兼容报告");
        }
        text(side, "apiDiffRef");
        text(side, "impactAssessmentRef");
        String apiImpact = selection(side, "apiImpact", "NONE", "LIMITED", "WIDESPREAD");
        String featureImpact = selection(side, "featureImpact", "MINOR_OR_FIX", "PRIMARY");
        boolean direction = flag(side, "productDirectionChanged");
        boolean architecture = flag(side, "architectureIncompatible");
        boolean covered = false;
        boolean incompatibility = false;
        var visited = new HashSet<String>();
        for (var sample : objects(side.get("consumerCases"))) {
            String consumer = text(sample, "consumerCase");
            text(sample, "observationRef");
            if (!visited.add(consumer)) {
                throw Problem.bad("同一消费者用例重复 " + consumer);
            }
            String baseline = selection(sample, "publishedOutcome", "PASS", "FAILED", "UNAVAILABLE");
            String candidate = selection(sample, "candidateOutcome", "PASS", "INCOMPATIBLE", "FAILED", "UNAVAILABLE");
            if (!"PASS".equals(baseline) || !Set.of("PASS", "INCOMPATIBLE").contains(candidate)) {
                return new Verdict("NOT_COVERED", "旧消费者缺少可比较的对照和实际结果");
            }
            covered = true;
            incompatibility |= "INCOMPATIBLE".equals(candidate);
        }
        if (!covered || incompatibility != !"NONE".equals(apiImpact)) {
            return new Verdict("NOT_COVERED", "消费者回归未覆盖，或与已登记 API 影响范围不一致");
        }
        String expected = direction || architecture || "WIDESPREAD".equals(apiImpact) ? "MAJOR"
                : "LIMITED".equals(apiImpact) || "PRIMARY".equals(featureImpact) ? "MINOR" : "PATCH";
        String observed = MavenLibraryVersion.advance(previous, version);
        var facts = map("expectedSegment", expected, "observedSegment", observed, "apiImpact", apiImpact);
        String reason = "与已发布版本 " + previous + " 比较，改动范围要求 " + expected + "，实际为 " + observed;
        return new Verdict(expected.equals(observed) ? "PASS" : "HIT", reason, false, facts);
    }

    private static String selection(Map<String, Object> material, String key, String... allowed) {
        String value = text(material, key);
        if (!List.of(allowed).contains(value)) {
            throw Problem.bad("无效的发布兼容证据字段 " + key);
        }
        return value;
    }
}
