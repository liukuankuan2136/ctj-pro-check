package com.procheck.cloud;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Pattern;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.objects;

/** 校验构建与制品来源提交的 Maven 结构化结果。 */
final class MavenEvidence {
    private static final Pattern SHA256 = Pattern.compile("[0-9a-fA-F]{64}");
    private static final Pattern COORDINATE_SEGMENT = Pattern.compile("[A-Za-z0-9_.-]+");
    private static final Set<String> SCOPES = Set.of("compile", "provided", "runtime", "test", "system", "import");

    private MavenEvidence() {}

    static EvidenceChecks.Verdict releaseLock(Map<String, Object> material) {
        text(material, "productionBuildRef");
        text(material, "dependencyLockRef");
        text(material, "publicationHistoryRef");
        if (!flag(material, "productionBuild")) {
            return new EvidenceChecks.Verdict("NOT_COVERED", "需要实际生产构建的依赖锁定");
        }
        boolean complete = flag(material, "lockComplete");
        boolean approved = false;
        var seen = new LinkedHashSet<String>();
        var violations = new ArrayList<String>();
        for (var row : objects(material.get("locks"))) {
            String key = coordinate(text(row, "coordinate"));
            String requested = text(row, "requestedVersion");
            String version = version(row, "lockedVersion");
            String lockedDigest = digest(text(row, "artifactSha256"));
            if (!seen.add(key)) {
                throw Problem.bad("生产锁定含重复坐标 " + key);
            }
            if (snapshot(requested) || snapshot(version)) {
                if (row.get("securityExceptionRef") == null) {
                    violations.add(key + " 请求或锁定了未批准的快照 " + requested + " → " + version);
                } else {
                    text(row, "securityExceptionRef");
                    approved = true;
                }
                continue;
            }
            var history = strings(row.get("publicationDigests"), "publicationDigests").stream()
                    .map(MavenEvidence::digest).collect(java.util.stream.Collectors.toSet());
            if (history.isEmpty()) {
                complete = false;
            } else if (history.size() != 1 || !history.contains(lockedDigest)) {
                violations.add(key + ":" + version + " 的锁定摘要与发布记录不唯一或不一致");
            }
        }
        if (!violations.isEmpty()) {
            return new EvidenceChecks.Verdict("HIT", summarize(violations), approved);
        }
        if (!complete) {
            return new EvidenceChecks.Verdict("NOT_COVERED", "生产锁定不完整，或正式版本缺少可查的发布摘要", approved);
        }
        return new EvidenceChecks.Verdict("PASS", "正式版本与唯一发布摘要一致，快照仅限本报告中经管理员确认的安全包", approved);
    }

    static EvidenceChecks.Verdict resolution(Map<String, Object> material) {
        for (String key : List.of("jobId", "mavenVersion", "scopeReviewRef", "baselineTreeRef", "headTreeRef")) {
            text(material, key);
        }
        if (!flag(material, "treesComplete")) {
            return new EvidenceChecks.Verdict("NOT_COVERED", "需要从同一构建条件采集两侧完整的有效依赖树");
        }
        var baseline = graph(material, "baselineDependencies");
        var current = graph(material, "headDependencies");
        var feature = normalizedCoordinates(material.get("featureCoordinates"), "featureCoordinates");
        if (feature.isEmpty()) {
            throw Problem.bad("依赖升级报告需要明确功能范围坐标");
        }
        boolean assessmentsComplete = flag(material, "assessmentsComplete");
        Map<String, Boolean> assessments = new LinkedHashMap<>();
        for (var row : objects(material.get("assessments"))) {
            String key = coordinate(text(row, "coordinate"));
            text(row, "impactReviewRef");
            text(row, "regressionReportRef");
            if (assessments.putIfAbsent(key, flag(row, "regressionPassed")) != null) {
                throw Problem.bad("同一坐标重复提交评估 " + key);
            }
        }
        var changed = new LinkedHashSet<>(baseline.keySet());
        changed.addAll(current.keySet());
        var violations = new ArrayList<String>();
        boolean missing = false;
        for (String key : changed) {
            Effective before = baseline.get(key);
            Effective after = current.get(key);
            if (feature.contains(key) || sameResolution(before, after)) {
                continue;
            }
            Boolean regression = assessments.get(key);
            if (Boolean.FALSE.equals(regression) || regression == null && assessmentsComplete) {
                violations.add(key + "：" + describe(before) + " → " + describe(after)
                        + (regression == null ? "，没有评估及回归记录" : "，回归未通过"));
            } else if (regression == null) {
                missing = true;
            }
        }
        if (!violations.isEmpty()) {
            return new EvidenceChecks.Verdict("HIT", summarize(violations));
        }
        return missing ? new EvidenceChecks.Verdict("NOT_COVERED", "有功能范围外的仲裁变化，但评估清单不完整")
                : new EvidenceChecks.Verdict("PASS", "功能范围外的有效版本和作用域未改变，或已完成评估与通过的回归");
    }

    private record Effective(String version, String scope, String resolutionPath) {}

    private static Map<String, Effective> graph(Map<String, Object> report, String key) {
        var rows = new LinkedHashMap<String, Effective>();
        for (var row : objects(report.get(key))) {
            String coordinate = coordinate(text(row, "coordinate"));
            String scope = text(row, "scope");
            if (!SCOPES.contains(scope)) {
                throw Problem.bad("未知的 Maven 作用域 " + scope);
            }
            var dependency = new Effective(version(row, "version"), scope, text(row, "resolutionPath"));
            if (rows.putIfAbsent(coordinate, dependency) != null) {
                throw Problem.bad("有效依赖树含重复坐标 " + coordinate);
            }
        }
        return rows;
    }

    private static boolean sameResolution(Effective before, Effective after) {
        if (before == null || after == null) {
            return before == after;
        }
        return Objects.equals(before.version(), after.version()) && Objects.equals(before.scope(), after.scope());
    }

    private static String describe(Effective value) {
        if (value == null) {
            return "未引入";
        }
        return value.version() + "/" + value.scope() + "（" + value.resolutionPath() + "）";
    }

    private static Set<String> normalizedCoordinates(Object value, String key) {
        var result = new LinkedHashSet<String>();
        for (String item : strings(value, key)) {
            if (!result.add(coordinate(item))) {
                throw Problem.bad("证据坐标重复 " + item);
            }
        }
        return result;
    }

    private static String coordinate(String raw) {
        String[] parts = raw.split(":", -1);
        if (parts.length < 2 || parts.length > 4
                || !Arrays.stream(parts).allMatch(part -> COORDINATE_SEGMENT.matcher(part).matches())) {
            throw Problem.bad("无效的 Maven 坐标 " + raw);
        }
        return parts.length == 2 ? raw + ":jar" : raw;
    }

    private static List<String> strings(Object value, String key) {
        if (value instanceof List<?> list
                && list.stream().allMatch(item -> item instanceof String s && !s.isBlank() && s.length() <= 2048)) {
            return list.stream().map(item -> ((String) item).strip()).toList();
        }
        throw Problem.bad("无效的证据列表 " + key);
    }

    private static String version(Map<String, Object> row, String key) {
        String value = text(row, key);
        if (value.contains("${") || value.startsWith("[") || value.startsWith("(")
                || Set.of("RELEASE", "LATEST").contains(value.toUpperCase(Locale.ROOT))) {
            throw Problem.bad("证据需要有效解析版本 " + key);
        }
        return value;
    }

    private static boolean snapshot(String value) {
        return value.toUpperCase(Locale.ROOT).endsWith("-SNAPSHOT");
    }

    private static String digest(String value) {
        if (!SHA256.matcher(value).matches()) {
            throw Problem.bad("制品摘要必须为 64 位 SHA-256 十六进制");
        }
        return value.toLowerCase(Locale.ROOT);
    }

    private static String summarize(List<String> violations) {
        String summary = String.join("。", violations.subList(0, Math.min(5, violations.size())));
        return violations.size() <= 5 ? summary : summary + "。共 " + violations.size() + " 项，完整明细见证据材料";
    }
}
