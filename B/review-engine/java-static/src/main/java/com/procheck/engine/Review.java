package com.procheck.engine;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.*;

public final class Review {
    private Review() {}

    public interface Snapshot {
        String base();
        String head();
        List<String> paths(String revision);
        Optional<String> read(String revision, String path);
        // 原始字节能力可选。调用方需要区分能力缺失和文件删除时，结合固定版本的 paths 判断。
        default Optional<byte[]> readBytes(String revision, String path) { return Optional.empty(); }
        List<Change> changes();
        String commitFor(String path, int line);
        String commitForFile(String path);
    }

    public record Change(String oldPath, String path, String kind, Set<Integer> lines, Set<Integer> oldLines) {}
    public record Module(String moduleKey, String pathPrefix, Set<String> stacks) {
        public boolean contains(String path) {
            return path != null && (pathPrefix.isEmpty() || path.startsWith(pathPrefix + "/"));
        }
    }
    public record Input(Snapshot git, Module module, List<Change> changes, List<String> paths,
                        Set<String> followUpPaths, Map<String, Object> parameters, List<Module> modules) {
        public String previousPath(String path) {
            return changes.stream().filter(c -> path.equals(c.path())).findFirst()
                    .map(c -> c.kind().equals("ADDED") ? path : c.oldPath()).orElse(path);
        }
        public boolean owns(String path) {
            return modules.stream().filter(m -> m.contains(path))
                    .max(Comparator.comparingInt(m -> m.pathPrefix().length())).map(module::equals).orElse(false);
        }
    }

    public interface Detector {
        String id();
        default String version() { return "1"; }
        Result scan(Input input);
    }

    public record Evidence(String revision, String path, Integer startLine, Integer endLine,
                           String symbol, String fileDigest, String anchorText, String sourceUrl) {}
    public record Hit(String key, String title, String description, String verification, List<Evidence> evidence,
                      List<Evidence> causes, String commitSha, String insufficientEvidenceReason,
                      Map<String, Object> details) {
        public Hit(String key, String title, String description, String verification, Evidence location) {
            this(key, title, description, verification, List.of(location), List.of(location), null, null, Map.of());
        }
    }
    public record Coverage(String path, String status, String reason, String aspect) {
        public Coverage(String path, String status, String reason) { this(path, status, reason, null); }
    }
    public record Result(List<Coverage> coverage, List<Hit> rawHits, List<Hit> newHits,
                         Map<String, List<Map<String, Object>>> summaries) {}

    public static String normalize(String source) {
        if (source.startsWith("\uFEFF")) source = source.substring(1);
        return source.replace("\r\n", "\n").replace('\r', '\n');
    }
    public static Evidence evidence(String revision, String path, String content, int start, int end, String symbol) {
        String normalized = normalize(content);
        String[] lines = normalized.split("\n", -1);
        start = Math.max(1, Math.min(start, lines.length));
        end = Math.max(start, Math.min(end, lines.length));
        String anchor = String.join("\n", Arrays.copyOfRange(lines, start - 1, Math.min(end, start + 7)));
        try {
            String digest = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest(normalized.getBytes(StandardCharsets.UTF_8)));
            return new Evidence(revision, path, start, end, symbol, digest, anchor, null);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    public static final class Output {
        public final List<Coverage> coverage = new ArrayList<>();
        public final List<Hit> raw = new ArrayList<>();
        public final List<Hit> added = new ArrayList<>();
        public final Map<String, List<Map<String, Object>>> summaries = new LinkedHashMap<>();

        public void compare(String path, List<Hit> base, List<Hit> head) {
            Map<String, Integer> remaining = new HashMap<>();
            for (Hit hit : base) remaining.merge(hit.key(), 1, Integer::sum);
            for (Hit hit : head) {
                raw.add(hit);
                int count = remaining.getOrDefault(hit.key(), 0);
                if (count == 0) added.add(hit);
                else remaining.put(hit.key(), count - 1);
            }
            mark(path, head.isEmpty() ? "PASS" : "HIT", head.isEmpty() ? "已检查" : "待审提交存在原始命中");
        }
        public void mark(String path, String status, String reason) {
            coverage.add(new Coverage(path, status, reason));
        }
        public void mark(String path, String status, String reason, String aspect) {
            coverage.add(new Coverage(path, status, reason, aspect));
        }
        public Result result() {
            if (coverage.isEmpty()) mark(null, "NOT_TRIGGERED", "相关文件未变化");
            return new Result(coverage, raw, added, summaries);
        }
    }
}
