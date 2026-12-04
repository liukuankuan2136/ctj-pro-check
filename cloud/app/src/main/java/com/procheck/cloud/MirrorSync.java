package com.procheck.cloud;

import com.procheck.cloud.Access.Repo;
import jakarta.annotation.PreDestroy;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.io.InputStream;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermissions;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.locks.ReentrantLock;

/** 在审查运行前确保本地 Git 镜像包含固定版本，缺失时按受限 refspec 自动拉取。 */
@Component
final class MirrorSync {
    private static final int MAX_OUTPUT = 64 * 1024;
    private static final int MIN_TIMEOUT = 5;
    private static final int MAX_TIMEOUT = 300;
    private final String gitBin;
    private final int timeoutSeconds;
    private final String token;
    private final Path askpass;
    private final Path askpassDirectory;
    private final boolean windows = System.getProperty("os.name").toLowerCase(Locale.ROOT).startsWith("windows");
    private final Map<String, ReentrantLock> locks = new ConcurrentHashMap<>();

    MirrorSync(Environment env) {
        gitBin = env.getProperty("PROCHECK_GIT_BIN", "git").strip();
        if (gitBin.isEmpty()) throw new IllegalStateException("PROCHECK_GIT_BIN 不能为空");
        if ((gitBin.contains("/") || gitBin.contains("\\")) && !Files.isRegularFile(Path.of(gitBin))) {
            throw new IllegalStateException("PROCHECK_GIT_BIN 指向的文件不存在：" + gitBin);
        }
        int timeout = env.getProperty("PROCHECK_GIT_FETCH_TIMEOUT_SECONDS", Integer.class, 30);
        if (timeout < MIN_TIMEOUT || timeout > MAX_TIMEOUT) {
            throw new IllegalStateException("PROCHECK_GIT_FETCH_TIMEOUT_SECONDS 必须在 " + MIN_TIMEOUT + ".." + MAX_TIMEOUT + " 之间");
        }
        timeoutSeconds = timeout;
        token = env.getProperty("PROCHECK_GITLAB_API_TOKEN");
        String askpassValue = env.getProperty("PROCHECK_GIT_ASKPASS");
        Path configured = askpassValue == null || askpassValue.isBlank() ? null : Path.of(askpassValue);
        if (configured != null && !Files.isRegularFile(configured)) {
            throw new IllegalStateException("PROCHECK_GIT_ASKPASS 指向的文件不存在：" + configured);
        }
        Path directory = null;
        if (configured == null && token != null && !token.isBlank() && !windows) {
            try {
                directory = Files.createTempDirectory("procheck-git-askpass-");
                configured = directory.resolve("askpass.sh");
                Files.writeString(configured, "#!/bin/sh\ncase \"$1\" in\n  *sername*) printf '%s\\n' oauth2 ;;\n"
                        + "  *) printf '%s\\n' \"$PROCHECK_GITLAB_API_TOKEN\" ;;\nesac\n", StandardCharsets.UTF_8);
                permissions(directory, "rwx------");
                permissions(configured, "rwx------");
            } catch (IOException e) {
                throw new IllegalStateException("无法创建 Git 凭据辅助脚本", e);
            }
        }
        askpass = configured;
        askpassDirectory = directory;
    }

    private static void permissions(Path path, String value) {
        try {
            Files.setPosixFilePermissions(path, PosixFilePermissions.fromString(value));
        } catch (UnsupportedOperationException | IOException ignored) {
            // 非 POSIX 文件系统由操作系统默认权限兜底；脚本本身不含凭据。
        }
    }

    @PreDestroy
    void close() {
        if (askpassDirectory == null) {
            return;
        }
        try (var paths = Files.walk(askpassDirectory)) {
            for (Path path : paths.sorted(Comparator.reverseOrder()).toList()) {
                try {
                    Files.deleteIfExists(path);
                } catch (IOException ignored) {
                }
            }
        } catch (IOException ignored) {
        }
    }

    void ensureMr(Repo repo, long iid, String target, String base, String head) {
        GitSnapshot.requireSha(base);
        GitSnapshot.requireSha(head);
        if (iid <= 0 || target == null || !validRef(target) || !repo.targetBranches().contains(target)) {
            throw new IllegalArgumentException("Git 镜像同步参数无效");
        }
        Path mirror = repo.git();
        if (present(mirror, base) && present(mirror, head)) {
            return;
        }
        String remote = remote(repo, head);
        ReentrantLock lock = lock(repo);
        lock.lock();
        try {
            if (present(mirror, base) && present(mirror, head)) {
                return;
            }
            fetch(repo, remote, List.of(
                    "+refs/merge-requests/" + iid + "/head:refs/procheck/merge-requests/" + iid + "/head",
                    "+refs/heads/" + target + ":refs/remotes/gitlab/" + target));
            if (!present(mirror, head)) {
                cover(repo, remote, head);
            }
            if (!present(mirror, base)) {
                cover(repo, remote, base);
            }
            if (!present(mirror, head)) {
                throw new IllegalArgumentException("Git 镜像自动同步后仍缺少待审提交 " + shortSha(head)
                        + "，可能已强制推送或缺少 read_repository 权限；请重新审查重试");
            }
            if (!present(mirror, base)) {
                throw new IllegalArgumentException("Git 镜像自动同步后仍缺少基准提交 " + shortSha(base)
                        + "，可能目标分支已强制推送或镜像不完整；请重新审查重试");
            }
        } finally {
            lock.unlock();
        }
    }

    void ensureBranch(Repo repo, String branch) {
        if (branch == null || !validRef(branch) || !repo.targetBranches().contains(branch)) {
            throw new IllegalArgumentException("分支未登记");
        }
        Path mirror = repo.git();
        if (!syncable(repo)) {
            return;
        }
        ReentrantLock lock = lock(repo);
        lock.lock();
        try {
            fetch(repo, repo.remoteUrl(), List.of("+refs/heads/" + branch + ":refs/heads/" + branch));
            String head;
            try {
                head = GitSnapshot.ref(mirror, "refs/heads/" + branch);
            } catch (IllegalArgumentException e) {
                throw new IllegalArgumentException("自动同步后仍无法读取远程分支 " + branch
                        + "，请确认分支存在且凭据具有 read_repository 权限");
            }
            try {
                GitSnapshot.ref(mirror, head + "^1");
            } catch (IllegalArgumentException e) {
                throw new IllegalArgumentException("自动同步后仍无法读取分支头的第一父提交，请确认镜像完整");
            }
        } finally {
            lock.unlock();
        }
    }

    private boolean syncable(Repo repo) {
        String value = repo.remoteUrl();
        if (value == null || value.isBlank()) {
            return false;
        }
        URI uri;
        try {
            uri = URI.create(value);
        } catch (IllegalArgumentException e) {
            return false;
        }
        if (uri.getUserInfo() != null) {
            return false;
        }
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.ROOT);
        if (!Set.of("http", "https", "file").contains(scheme)) {
            return false;
        }
        return token != null && !token.isBlank() && ("file".equals(scheme) || askpass != null);
    }

    private String remote(Repo repo, String head) {
        String value = repo.remoteUrl();
        if (value == null || value.isBlank()) {
            throw new IllegalArgumentException("Git 镜像缺少提交 " + shortSha(head)
                    + "，且该仓库未配置可用的远程地址；请先同步镜像");
        }
        if (syncable(repo)) {
            return value;
        }
        boolean http = value.startsWith("http://") || value.startsWith("https://");
        if (http && (token == null || token.isBlank())) {
            throw new IllegalArgumentException("Git 镜像缺少提交 " + shortSha(head)
                    + "，且自动同步未启用（未配置 PROCHECK_GITLAB_API_TOKEN）；请先同步镜像");
        }
        if (http && askpass == null) {
            throw new IllegalArgumentException("Git HTTP 凭据未配置：请设置 PROCHECK_GIT_ASKPASS");
        }
        throw new IllegalArgumentException("Git 镜像缺少提交 " + shortSha(head) + "，且远程地址不受支持；请先同步镜像");
    }

    private boolean present(Path mirror, String sha) {
        Exec result = run(List.of(gitBin, "--git-dir=" + gitDir(mirror), "cat-file", "-e", sha + "^{commit}"),
                Math.min(timeoutSeconds, 10), false);
        return !result.timedOut() && result.code() == 0;
    }

    private void fetch(Repo repo, String remote, List<String> refspecs) {
        Exec result = run(command(repo, remote, refspecs), timeoutSeconds, true);
        if (result.code() != 0 && retryable(result.output())) {
            sleep(400);
            result = run(command(repo, remote, refspecs), timeoutSeconds, true);
        }
        if (result.timedOut()) {
            throw new IllegalArgumentException("Git 镜像自动同步超时（" + timeoutSeconds
                    + " 秒），请检查网络或调大 PROCHECK_GIT_FETCH_TIMEOUT_SECONDS 后重新审查");
        }
        if (result.code() != 0) {
            if (result.output() != null && (result.output().contains("couldn't find remote ref")
                    || result.output().contains("remote ref does not exist"))) {
                throw new IllegalArgumentException("自动同步无法读取远程分支或 MR 引用，请确认分支/MR 存在且凭据具有 read_repository 权限");
            }
            String output = sanitize(result.output());
            throw new IllegalArgumentException(output.isEmpty()
                    ? "Git 镜像自动同步失败（exit " + result.code() + "），请检查镜像目录权限、Git HTTP 凭据与网络"
                    : "Git 镜像自动同步失败（exit " + result.code() + "）：" + output);
        }
    }

    private void cover(Repo repo, String remote, String sha) {
        run(command(repo, remote, List.of(sha)), Math.min(timeoutSeconds, 15), true);
    }

    private List<String> command(Repo repo, String remote, List<String> refspecs) {
        var command = new ArrayList<>(List.of(gitBin, "--git-dir=" + gitDir(repo.git()),
                "fetch", "--no-tags", "--quiet", remote));
        command.addAll(refspecs);
        return command;
    }

    private Exec run(List<String> command, int timeout, boolean withAskpass) {
        Process process = null;
        try {
            var builder = new ProcessBuilder(command).redirectErrorStream(true);
            var environment = builder.environment();
            environment.keySet().removeIf(key -> key.toUpperCase(Locale.ROOT).startsWith("GIT_"));
            environment.put("GIT_TERMINAL_PROMPT", "0");
            environment.put("GIT_CONFIG_NOSYSTEM", "1");
            environment.put("GIT_CONFIG_GLOBAL", windows ? "NUL" : "/dev/null");
            if (token != null && !token.isBlank()) {
                environment.put("PROCHECK_GITLAB_API_TOKEN", token);
            }
            if (withAskpass && askpass != null) {
                environment.put("GIT_ASKPASS", askpass.toString());
            }
            process = builder.start();
            process.getOutputStream().close();
            InputStream input = process.getInputStream();
            FutureTask<byte[]> reader = new FutureTask<>(() -> input.readNBytes(MAX_OUTPUT + 1));
            Thread thread = new Thread(reader, "procheck-mirror-sync-output");
            thread.setDaemon(true);
            thread.start();
            if (!process.waitFor(timeout, TimeUnit.SECONDS)) {
                process.destroyForcibly();
                return new Exec(-1, "", true);
            }
            byte[] bytes;
            try {
                bytes = reader.get(5, TimeUnit.SECONDS);
            } catch (Exception e) {
                bytes = new byte[0];
            }
            String output = new String(bytes, 0, Math.min(bytes.length, MAX_OUTPUT), StandardCharsets.UTF_8);
            return new Exec(process.exitValue(), output, false);
        } catch (IOException e) {
            return new Exec(-1, "无法启动 Git：" + e.getMessage(), false);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return new Exec(-1, "Git 执行被中断", false);
        } finally {
            if (process != null && process.isAlive()) {
                process.destroyForcibly();
            }
        }
    }

    private static boolean retryable(String output) {
        if (output == null) {
            return false;
        }
        String text = output.toLowerCase(Locale.ROOT);
        return text.contains("cannot lock ref") || text.contains("connection reset")
                || text.contains("remote end hung up") || text.contains("early eof")
                || text.contains("the requested url returned error: 5");
    }

    private static void sleep(long millis) {
        try {
            Thread.sleep(millis);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    private String sanitize(String output) {
        String text = output == null ? "" : output;
        if (token != null && !token.isBlank()) {
            text = text.replace(token, "***");
        }
        String clean = text.replaceAll("\\p{Cntrl}", " ").replaceAll("\\s+", " ").strip();
        return clean.length() > 240 ? clean.substring(0, 240) + "…" : clean;
    }

    private static Path gitDir(Path repo) {
        if (Files.isRegularFile(repo.resolve("HEAD")) && Files.isDirectory(repo.resolve("objects"))) {
            return repo;
        }
        return Files.isDirectory(repo.resolve(".git")) ? repo.resolve(".git") : repo;
    }

    private ReentrantLock lock(Repo repo) {
        return locks.computeIfAbsent(repo.repositoryId(), ignored -> new ReentrantLock());
    }

    private static String shortSha(String sha) {
        return sha.substring(0, Math.min(12, sha.length()));
    }

    private static boolean validRef(String branch) {
        if (branch.isBlank() || branch.startsWith("-") || branch.startsWith("/") || branch.endsWith("/")
                || branch.endsWith(".") || branch.contains("..") || branch.contains("//") || branch.contains("@{")) {
            return false;
        }
        for (int i = 0; i < branch.length(); i++) {
            char value = branch.charAt(i);
            if (value <= ' ' || "~^:?*[\\".indexOf(value) >= 0) {
                return false;
            }
        }
        return true;
    }

    private record Exec(int code, String output, boolean timedOut) { }
}
