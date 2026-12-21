package com.procheck.cloud;

import com.procheck.engine.Review;
import com.procheck.engine.Review.Change;
import java.io.*;
import java.nio.*;
import java.nio.charset.*;
import java.nio.file.Path;
import java.util.*;
import java.util.concurrent.*;
import java.util.regex.Pattern;

final class GitSnapshot implements Review.Snapshot {
    private static final Pattern SHA = Pattern.compile("[0-9a-f]{40}|[0-9a-f]{64}");
    private static final Pattern HUNK = Pattern.compile("(?m)^@@ -(\\d+)(?:,(\\d+))? \\+(\\d+)(?:,(\\d+))? @@");
    private static final int MAX_OUTPUT = 16 * 1024 * 1024;
    private static final int MAX_CACHED_BLOB_BYTES = 8 * 1024 * 1024;
    private static final int MAX_CACHED_BLOBS = 1024;
    private final Path repo;
    private final String base;
    private final String head;
    private final Map<String, Map<String, Blob>> trees = new HashMap<>();
    private final Map<String, Map<String, String>> renames = new HashMap<>();
    private final List<Change> changes;
    private final Set<String> introduced;
    private final LinkedHashMap<String, byte[]> blobs = new LinkedHashMap<>(16, 0.75f, true);
    private int cachedBlobBytes;
    private record Blob(String mode, String oid) {}

    GitSnapshot(Path repo, String base, String head) {
        this.repo = repo;
        this.base = requireSha(base);
        this.head = requireSha(head);
        for (String revision : Set.copyOf(List.of(base, head))) {
            if (!"commit".equals(run(repo, "cat-file", "-t", revision).strip())) throw new IllegalArgumentException("快照对象必须为提交");
        }
        introduced = new HashSet<>(run(repo, "rev-list", "--no-merges", base + ".." + head).lines().toList());
        changes = readChanges();
    }

    static String ref(Path repo, String ref) {
        return requireSha(run(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").strip());
    }

    static String requireSha(String sha) {
        if (sha == null || !SHA.matcher(sha).matches()) throw new IllegalArgumentException("无效的 Git 提交 SHA");
        return sha;
    }
    @Override public String base() { return base; }
    @Override public String head() { return head; }
    @Override public List<Change> changes() { return changes; }

    @Override public List<String> paths(String revision) { return List.copyOf(tree(revision).keySet()); }

    @Override public Optional<String> read(String revision, String path) {
        var bytes = contents(revision, path);
        if (bytes.isEmpty()) {
            return Optional.empty();
        }
        try { return Optional.of(StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(bytes.get())).toString()); }
        catch (CharacterCodingException e) { throw new IllegalArgumentException("源码不是 UTF-8：" + path, e); }
    }

    @Override public Optional<byte[]> readBytes(String revision, String path) {
        // 检测器可能处理字节数组，整个运行复用的缓存不能被调用方改写。
        return contents(revision, path).map(bytes -> bytes.clone());
    }

    private Optional<byte[]> contents(String revision, String path) {
        Blob entry = tree(revision).get(path);
        if (entry == null) {
            return Optional.empty();
        }
        if (!Set.of("100644", "100755").contains(entry.mode())) {
            throw new IllegalArgumentException("文件类型无法作为源文件读取：" + path);
        }
        byte[] cached = blobs.get(entry.oid());
        if (cached != null) {
            return Optional.of(cached);
        }
        byte[] fresh = git(repo, "cat-file", "blob", entry.oid());
        if (fresh.length <= MAX_CACHED_BLOB_BYTES) {
            blobs.put(entry.oid(), fresh);
            cachedBlobBytes += fresh.length;
            var oldest = blobs.entrySet().iterator();
            while (cachedBlobBytes > MAX_CACHED_BLOB_BYTES || blobs.size() > MAX_CACHED_BLOBS) {
                cachedBlobBytes -= oldest.next().getValue().length;
                oldest.remove();
            }
        }
        return Optional.of(fresh);
    }

    @Override public String commitFor(String path, int line) {
        try {
            String[] fields = run(repo, "blame", "-w", "--line-porcelain", "-L", line + "," + line, head, "--", path)
                    .split("\\s+", 2);
            return introduced.contains(fields[0]) ? fields[0] : null;
        } catch (IllegalArgumentException e) { return null; }
    }

    @Override public String commitForFile(String path) {
        var lines = run(repo, "log", "-1", "--format=%H", base + ".." + head, "--", path).lines().toList();
        return lines.size() == 1 && introduced.contains(lines.get(0)) ? lines.get(0) : null;
    }
    String email(String commit) { return run(repo, "show", "-s", "--format=%ae", commit).strip(); }

    Optional<String> followPath(String revision, String path) {
        if (head.equals(revision) || tree(head).containsKey(path)) return Optional.of(path);
        try {
            requireSha(revision);
            var paths = renames.computeIfAbsent(revision, sha -> {
                Map<String, String> result = new HashMap<>();
                for (NameChange change : names(sha, head)) {
                    if (change.status == 'R') result.put(change.oldPath, change.path);
                }
                return result;
            });
            return Optional.of(paths.getOrDefault(path, path));
        } catch (IllegalArgumentException e) {
            // An unavailable previous object cannot prove that this path was deleted.
            return Optional.empty();
        }
    }

    private Map<String, Blob> tree(String revision) {
        if (!revision.equals(base) && !revision.equals(head)) throw new IllegalArgumentException("读取超出固定快照");
        return trees.computeIfAbsent(revision, sha -> {
            Map<String, Blob> entries = new LinkedHashMap<>();
            for (String entry : run(repo, "ls-tree", "-rz", sha).split("\u0000")) {
                if (entry.isEmpty()) continue;
                int tab = entry.indexOf('\t');
                String[] metadata = entry.substring(0, tab).split(" ");
                entries.put(entry.substring(tab + 1), new Blob(metadata[0], metadata[2]));
            }
            return entries;
        });
    }

    private record NameChange(char status, String oldPath, String path) {}

    private List<NameChange> names(String before, String after) {
        String[] entries = run(repo, "diff", "--no-ext-diff", "--no-textconv", "--name-status", "-z", "-M", before, after, "--").split("\u0000");
        List<NameChange> result = new ArrayList<>();
        for (int i = 0; i < entries.length && !entries[i].isEmpty();) {
            char status = entries[i++].charAt(0);
            String previous = entries[i++];
            String path = status == 'R' ? entries[i++] : previous;
            result.add(new NameChange(status, previous, path));
        }
        return result;
    }

    private List<Change> readChanges() {
        List<Change> result = new ArrayList<>();
        for (NameChange entry : names(base, head)) {
            char status = entry.status;
            String previous = entry.oldPath;
            String path = entry.path;
            String kind = switch (status) {
                case 'R' -> "RENAMED";
                case 'A' -> "ADDED";
                case 'D' -> "DELETED";
                default -> "MODIFIED";
            };
            Blob left = tree(base).get(previous);
            Blob right = tree(head).get(path);
            if (path.toLowerCase(Locale.ROOT).endsWith(".jar") && status == 'M'
                    && left != null && right != null && left.oid().equals(right.oid())) continue;
            Set<Integer> lines = new LinkedHashSet<>();
            Set<Integer> oldLines = new LinkedHashSet<>();
            if (!path.toLowerCase(Locale.ROOT).endsWith(".jar")) {
                // Per-file line information is only used for attribution. A large diff cannot invalidate other files.
                try {
                    var matcher = HUNK.matcher(run(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-color",
                            "--unified=0", "-M", base, head, "--", previous, path));
                    while (matcher.find()) {
                        addRange(oldLines, matcher.group(1), matcher.group(2));
                        addRange(lines, matcher.group(3), matcher.group(4));
                    }
                } catch (IllegalArgumentException ignored) {
                    // The detector will read the fixed objects and record any content error.
                }
            }
            result.add(new Change(previous, path, kind, Set.copyOf(lines), Set.copyOf(oldLines)));
        }
        return List.copyOf(result);
    }

    private static void addRange(Set<Integer> lines, String start, String length) {
        int first = Integer.parseInt(start);
        int count = length == null ? 1 : Math.min(200000, Integer.parseInt(length));
        for (int i = first; i < first + count; i++) lines.add(i);
    }

    private static String run(Path repo, String... args) {
        return new String(git(repo, args), StandardCharsets.UTF_8);
    }

    private static byte[] git(Path repo, String... args) {
        Process process = null;
        try {
            var command = new ArrayList<>(List.of("git", "--no-replace-objects", "--literal-pathspecs", "-C", repo.toString()));
            command.addAll(List.of(args));
            ProcessBuilder builder = new ProcessBuilder(command).redirectError(ProcessBuilder.Redirect.DISCARD);
            var env = builder.environment();
            env.keySet().removeIf(key -> key.toUpperCase(Locale.ROOT).startsWith("GIT_"));
            env.put("GIT_CONFIG_NOSYSTEM", "1");
            env.put("GIT_CONFIG_GLOBAL", System.getProperty("os.name").startsWith("Windows") ? "NUL" : "/dev/null");
            env.put("GIT_TERMINAL_PROMPT", "0");
            env.put("GIT_NO_LAZY_FETCH", "1");
            process = builder.start();
            process.getOutputStream().close();
            InputStream output = process.getInputStream();
            FutureTask<byte[]> read = new FutureTask<>(() -> output.readNBytes(MAX_OUTPUT + 1));
            Thread thread = new Thread(read, "procheck-git-output");
            thread.setDaemon(true);
            thread.start();
            byte[] bytes = read.get(20, TimeUnit.SECONDS);
            if (bytes.length > MAX_OUTPUT) throw new IllegalArgumentException("Git 输出超过限制");
            if (!process.waitFor(2, TimeUnit.SECONDS) || process.exitValue() != 0) {
                throw new IllegalArgumentException("Git 无法读取固定快照：" + args[0]);
            }
            return bytes;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalArgumentException("Git 读取被中断", e);
        } catch (IOException | ExecutionException | TimeoutException e) {
            throw new IllegalArgumentException("Git 对象读取失败或超时：" + args[0], e);
        } finally {
            if (process != null && process.isAlive()) process.destroyForcibly();
        }
    }
}
