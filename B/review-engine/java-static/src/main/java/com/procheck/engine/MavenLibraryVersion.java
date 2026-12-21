package com.procheck.engine;

import com.procheck.engine.Review.Detector;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.procheck.engine.Review.Output;
import com.procheck.engine.Review.Result;

import java.math.BigInteger;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.regex.Pattern;

/** 核对登记的二方库发布版本，以已发布制品为版本语义比较的基准。 */
public final class MavenLibraryVersion implements Detector {
    private static final Pattern COORDINATE = Pattern.compile("[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+");
    private static final Pattern VERSION = Pattern.compile("[0-9]{1,32}\\.[0-9]{1,32}\\.[0-9]{1,32}");

    public record Target(String coordinate, String previousRelease) {
        public boolean firstRelease() { return "first".equals(previousRelease); }
    }
    public record Release(String coordinate, String version, int line, int end, List<Integer> propertyLines) {}

    public static Target target(String text) {
        String[] parts = text == null ? new String[0] : text.split("@", -1);
        if (parts.length != 2 || !COORDINATE.matcher(parts[0]).matches()
                || !"first".equals(parts[1]) && !valid(parts[1])) {
            throw new IllegalArgumentException("发布目标应为 groupId:artifactId@first 或 @已发布三段版本");
        }
        return new Target(parts[0], parts[1]);
    }

    public static boolean valid(String version) { return version != null && VERSION.matcher(version).matches(); }

    public static String advance(String previous, String current) {
        var old = List.of(previous.split("\\."));
        var next = List.of(current.split("\\."));
        for (int i = 0; i < 3; i++) {
            int comparison = new BigInteger(next.get(i)).compareTo(new BigInteger(old.get(i)));
            if (comparison < 0) {
                return "BACKWARD";
            }
            if (comparison > 0) {
                return List.of("MAJOR", "MINOR", "PATCH").get(i);
            }
        }
        return "UNCHANGED";
    }

    public static Release read(String source) {
        var document = PomDetector.parse(source);
        var root = document.root();
        var top = document.sections().get(0);
        String group = inherited(root, "groupId");
        String version = inherited(root, "version");
        String ga = coordinate(group, root.value("artifactId"), top.properties());
        var value = PomDetector.resolveField(version, "releaseVersion", top.properties());
        var locations = new LinkedHashSet<Integer>();
        value.origins().forEach(node -> locations.add(node.line));
        boolean varies = document.unnamedProfile() || document.sections().stream().skip(1).anyMatch(section ->
                !Objects.equals(ga, coordinate(group, root.value("artifactId"), section.properties()))
                        || !Objects.equals(value.value(), PomDetector.resolveField(version, "releaseVersion", section.properties()).value()));
        var anchor = root.child("version").orElseGet(() -> root.child("parent").flatMap(node -> node.child("version")).orElse(root));
        return new Release(ga, varies ? null : value.value(), anchor.line, anchor.end, List.copyOf(locations));
    }

    private static String coordinate(String group, String artifact, Map<String, Xml.Node> properties) {
        String resolvedGroup = PomDetector.resolveField(group, "groupId", properties).value();
        String resolvedArtifact = PomDetector.resolveField(artifact, "artifactId", properties).value();
        if (resolvedGroup == null || resolvedArtifact == null) {
            return null;
        }
        String ga = resolvedGroup + ":" + resolvedArtifact;
        return COORDINATE.matcher(ga).matches() ? ga : null;
    }

    private static String inherited(Xml.Node root, String field) {
        return root.child(field).map(node -> node.text.toString().strip())
                .orElseGet(() -> root.child("parent").map(node -> node.value(field)).orElse(null));
    }

    @Override public String id() { return "maven.library-release-version"; }

    @Override public Result scan(Input input) {
        String path = (String) input.parameters().get("evidenceSubject");
        var target = target((String) input.parameters().get("evidenceTarget"));
        var out = new Output();
        if (!input.paths().contains(path)) {
            return out.result();
        }
        try {
            var before = input.git().read(input.git().base(), input.previousPath(path));
            var after = input.git().read(input.git().head(), path);
            if (after.isEmpty()) {
                out.mark(path, "NOT_COVERED", "待审提交中缺少登记的发布 POM");
                return out.result();
            }
            var current = read(after.get());
            if (!target.coordinate().equals(current.coordinate()) || current.version() == null) {
                out.mark(path, "NOT_COVERED", "发布制品坐标不一致或版本需要外部有效模型");
                return out.result();
            }
            var issue = issue(current, after.get(), input.git().head(), path, target);
            var baseline = before.map(MavenLibraryVersion::read);
            if (!issue.isEmpty() && baseline.isPresent() && baseline.get().version() == null) {
                out.raw.addAll(issue);
                out.mark(path, "HIT", "待审发布版本不符合三段格式或首发要求");
                out.mark(path, "NOT_COVERED", "基准版本无法解析，待确认是否为新增问题", "sourceBaseline");
            } else {
                var previous = baseline.filter(value -> target.coordinate().equals(value.coordinate()))
                        .map(value -> issue(value, before.orElseThrow(), input.git().base(), input.previousPath(path), target)).orElse(List.of());
                out.compare(path, previous, issue);
            }
        } catch (IllegalArgumentException e) {
            out.mark(path, "ERROR", Objects.toString(e.getMessage(), "发布 POM 分析失败"));
        }
        return out.result();
    }

    private static List<Hit> issue(Release version, String source, String revision, String path, Target target) {
        String error = !valid(version.version()) ? "发布版本必须使用主版本号、次版本号和修订号三段"
                : target.firstRelease() && !"1.0.0".equals(version.version()) ? "二方库首次发布的版本必须为 1.0.0" : null;
        if (error == null) {
            return List.of();
        }
        var locations = new LinkedHashSet<Review.Evidence>();
        locations.add(Review.evidence(revision, path, source, version.line(), version.end(), target.coordinate()));
        for (int line : version.propertyLines()) {
            locations.add(Review.evidence(revision, path, source, line, line, target.coordinate()));
        }
        return List.of(new Hit("library-release-version:" + target.coordinate(), "内部库发布版本不符合约定",
                error + "，当前值为 " + version.version(), "按制品的发布历史和兼容范围调整版本。",
                List.copyOf(locations), List.copyOf(locations), null, null, Map.of("releaseVersion", version.version())));
    }
}
