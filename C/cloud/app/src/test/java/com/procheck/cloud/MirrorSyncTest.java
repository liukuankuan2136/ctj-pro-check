package com.procheck.cloud;

import com.procheck.cloud.Access.Repo;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.*;

final class MirrorSyncTest {
    private Path source;
    private Path mirror;
    private Repo repo;
    private MirrorSync sync;
    private String a;
    private String b;

    @BeforeEach
    void setUp() throws Exception {
        source = Files.createTempDirectory("procheck-mirror-source-");
        mirror = source.resolveSibling(source.getFileName() + "-mirror.git");
        git(source, "init", "-q", "-b", "main");
        git(source, "config", "user.email", "test@example.test");
        git(source, "config", "user.name", "test");
        git(source, "config", "commit.gpgsign", "false");
        Files.writeString(source.resolve("a.txt"), "a\n");
        git(source, "add", "a.txt");
        git(source, "commit", "-qm", "A");
        a = rev(source, "HEAD");
        run(null, "clone", "--bare", "-q", source.toString(), mirror.toString());
        Files.writeString(source.resolve("a.txt"), "b\n");
        git(source, "commit", "-qam", "B");
        b = rev(source, "HEAD");
        git(source, "update-ref", "refs/merge-requests/7/head", b);
        repo = new Repo("test-repo", "测试", "mirror", Set.of("main"), Set.of(), mirror,
                List.of(), null, 1L, source.toUri().toString());
        sync = new MirrorSync(new MockEnvironment()
                .withProperty("PROCHECK_GITLAB_API_TOKEN", "dummy-token")
                .withProperty("PROCHECK_GIT_BIN", "git"));
    }

    @AfterEach
    void tearDown() throws IOException {
        if (sync != null) sync.close();
        delete(mirror);
        delete(source);
    }

    @Test
    void syncsFixedMrRevisions() {
        assertThrows(IllegalArgumentException.class, () -> new GitSnapshot(mirror, a, b));
        sync.ensureMr(repo, 7, "main", a, b);
        assertDoesNotThrow(() -> new GitSnapshot(mirror, a, b));
        assertEquals(b, rev(mirror, "refs/procheck/merge-requests/7/head"));
        assertEquals(b, rev(mirror, "refs/remotes/gitlab/main"));
    }

    @Test
    void skipsNetworkWhenObjectsExist() {
        sync.ensureMr(repo, 7, "main", a, b);
        var offline = new Repo("test-repo", "测试", "mirror", Set.of("main"), Set.of(), mirror,
                List.of(), null, 1L, "file:///does-not-exist/repo.git");
        assertDoesNotThrow(() -> sync.ensureMr(offline, 7, "main", a, b));
    }

    @Test
    void reportsFailureWhenRevisionCannotBeFetched() throws Exception {
        Path empty = Files.createTempDirectory("procheck-mirror-empty-");
        try {
            run(null, "init", "--bare", "-q", empty.toString());
            var missing = new Repo("test-repo", "测试", "mirror", Set.of("main"), Set.of(), mirror,
                    List.of(), null, 1L, empty.toUri().toString());
            var error = assertThrows(IllegalArgumentException.class, () -> sync.ensureMr(missing, 7, "main", a, b));
            assertTrue(error.getMessage().contains("自动同步") || error.getMessage().contains("仍缺少"), error.getMessage());
            assertFalse(error.getMessage().contains("dummy-token"));
        } finally {
            delete(empty);
        }
    }

    @Test
    void branchSyncAlwaysRefreshesLocalBranch() throws Exception {
        sync.ensureMr(repo, 7, "main", a, b);
        Files.writeString(source.resolve("a.txt"), "c\n");
        git(source, "commit", "-qam", "C");
        String c = rev(source, "HEAD");
        sync.ensureBranch(repo, "main");
        assertEquals(c, rev(mirror, "refs/heads/main"));
        assertDoesNotThrow(() -> GitSnapshot.ref(mirror, c + "^1"));
    }

    @Test
    void branchSyncStaysDisabledWithoutToken() throws Exception {
        sync = new MirrorSync(new MockEnvironment().withProperty("PROCHECK_GIT_BIN", "git"));
        String before = rev(mirror, "refs/heads/main");
        Files.writeString(source.resolve("a.txt"), "c\n");
        git(source, "commit", "-qam", "C");
        assertDoesNotThrow(() -> sync.ensureBranch(repo, "main"));
        assertEquals(before, rev(mirror, "refs/heads/main"));
    }

    @Test
    void validatesConfiguration() {
        assertThrows(IllegalStateException.class,
                () -> new MirrorSync(new MockEnvironment().withProperty("PROCHECK_GIT_FETCH_TIMEOUT_SECONDS", "1")));
        assertThrows(IllegalStateException.class,
                () -> new MirrorSync(new MockEnvironment().withProperty("PROCHECK_GIT_BIN", "/missing/git")));
    }

    private static String rev(Path repository, String ref) {
        try {
            return run(repository, "rev-parse", ref).strip();
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private static void git(Path repository, String... args) throws IOException, InterruptedException {
        run(repository, args);
    }

    private static String run(Path repository, String... args) throws IOException, InterruptedException {
        var command = new ArrayList<String>();
        command.add("git");
        if (repository != null) {
            command.add("-C");
            command.add(repository.toString());
        }
        command.addAll(Arrays.asList(args));
        var process = new ProcessBuilder(command).redirectErrorStream(true).start();
        String output = new String(process.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
        if (process.waitFor() != 0) throw new IllegalStateException(output);
        return output;
    }

    private static void delete(Path directory) throws IOException {
        if (directory == null || !Files.exists(directory)) return;
        try (var paths = Files.walk(directory)) {
            for (Path path : paths.sorted(Comparator.reverseOrder()).toList()) {
                if (System.getProperty("os.name").startsWith("Windows") && Files.isRegularFile(path)) {
                    Files.setAttribute(path, "dos:readonly", false);
                }
                Files.deleteIfExists(path);
            }
        }
    }
}
