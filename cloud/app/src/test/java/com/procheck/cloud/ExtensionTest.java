package com.procheck.cloud;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.procheck.business.BusinessDetector;
import com.procheck.engine.Review;
import com.procheck.engine.Review.*;
import org.junit.jupiter.api.*;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.context.annotation.Bean;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicReference;
import static com.procheck.cloud.Values.*;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest(classes = {Cloud.class, ExtensionTest.Extensions.class}, properties = {
        "spring.profiles.active=demo",
        "spring.datasource.url=jdbc:h2:mem:extensions;DB_CLOSE_DELAY=-1",
        "PROCHECK_DEMO_ADMIN_TOKEN=test-admin",
        "PROCHECK_DEMO_DEV_TOKEN=test-dev",
        "PROCHECK_DEMO_PRODUCT_TOKEN=test-product"
})
@AutoConfigureMockMvc
class ExtensionTest {
    static final Path REPO = repository();
    static final String PREFIX = "/api/v1/repositories/repo-demo";
    static final AtomicReference<Gate> GATE = new AtomicReference<>();
    record Gate(CountDownLatch entered, CountDownLatch release) {}
    @Autowired MockMvc mvc;
    @Autowired ObjectMapper json;

    @DynamicPropertySource static void properties(DynamicPropertyRegistry properties) {
        properties.add("PROCHECK_DEMO_REPO", REPO::toString);
        Path registry = REPO.resolve("access-registry.json");
        try {
            var extra = map("repositoryId", "repo-pilot", "productName", "试点", "repositoryName", "pilot",
                    "targetBranches", List.of("pilot-branch"), "aliases", List.of("http://git.example.test:8888/team/pilot.git"),
                    "git", REPO.toString(), "modules", List.of(map("moduleKey", "root", "pathPrefix", "", "stacks", List.of("JAVA"))));
            new ObjectMapper().writeValue(registry.toFile(), map("repositories", List.of(extra), "users", List.of(),
                    "demoAdminRepositories", List.of("repo-pilot")));
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
        properties.add("PROCHECK_REGISTRY", registry::toString);
    }

    @AfterAll static void cleanup() throws IOException {
        try (var paths = Files.walk(REPO)) {
            for (Path path : paths.sorted(Comparator.reverseOrder()).toList()) {
                if (System.getProperty("os.name").startsWith("Windows") && Files.isRegularFile(path)) {
                    Files.setAttribute(path, "dos:readonly", false);
                }
                Files.delete(path);
            }
        }
    }

    @Test void gitLabAllowsPrivateHttpAndHttpsInstances() {
        String intranet = "http://172.16.22.90:8888";
        assertThat(GitLab.instanceUrl(intranet + "/")).isEqualTo(intranet);
        assertThat(GitLab.instanceUrl("https://gitlab.example.test/")).isEqualTo("https://gitlab.example.test");
        for (String rejected : List.of("http://172.32.22.90:8888", "http://gitlab.example.test",
                "http://user@172.16.22.90:8888", intranet + "?query=1", intranet + "#fragment")) {
            assertThatThrownBy(() -> GitLab.instanceUrl(rejected)).isInstanceOf(IllegalStateException.class);
        }
    }

    @Test void rawBytesCannotChangeOtherReadsOfTheFixedGitBlob() {
        String base = GitSnapshot.ref(REPO, "refs/heads/main");
        String head = GitSnapshot.ref(REPO, "refs/heads/demo/review");
        var snapshot = new GitSnapshot(REPO, base, head);
        assertThat(snapshot.readBytes(base, "marker.txt")).isEmpty();
        String expected = snapshot.read(head, "marker.txt").orElseThrow();
        byte[] raw = snapshot.readBytes(head, "marker.txt").orElseThrow();
        assertThat(raw).isEqualTo(expected.getBytes(StandardCharsets.UTF_8));
        raw[0] ^= 0x7f;
        assertThat(snapshot.readBytes(head, "marker.txt").orElseThrow()).isEqualTo(expected.getBytes(StandardCharsets.UTF_8));
        assertThat(snapshot.read(head, "marker.txt")).contains(expected);
    }

    @Test void demoAdminCanSelectAndScanARegisteredBranchWithoutAnMr() throws Exception {
        String endpoint = "/api/v1/repositories";
        assertThat(objects(getData(endpoint, "test-admin").get("items"))).anySatisfy(repo -> {
            assertThat(repo).containsEntry("repositoryId", "repo-pilot")
                    .containsEntry("targetBranches", List.of("pilot-branch"))
                    .containsEntry("remoteUrl", "http://git.example.test:8888/team/pilot.git")
                    .containsEntry("roles", List.of("ADMIN"));
        }).anySatisfy(repo -> assertThat(repo).containsEntry("repositoryId", "repo-demo"));
        assertThat(objects(getData(endpoint, "test-dev").get("items"))).extracting(repo -> repo.get("repositoryId"))
                .containsExactly("repo-demo");
        String rules = endpoint + "/repo-pilot/effective-rules?targetBranch=pilot-branch";
        assertThat(getData(rules, "test-admin")).containsEntry("snapshotId", null);
        mvc.perform(get(rules).header("Authorization", "Bearer test-dev")).andExpect(status().isForbidden());
        mvc.perform(get(endpoint + "/resolve").param("remote", "http://git.example.test:8888/team/pilot.git")
                .header("Authorization", "Bearer test-admin")).andExpect(status().isOk());
        mvc.perform(post(endpoint + "/repo-pilot/merge-requests/1/rescan").header("Authorization", "Bearer test-admin"))
                .andExpect(status().isBadRequest());

        String scans = endpoint + "/repo-pilot/branch-runs?targetBranch=pilot-branch";
        mvc.perform(post(scans).header("Authorization", "Bearer test-dev")).andExpect(status().isForbidden());
        mvc.perform(post(scans).header("Authorization", "Bearer test-admin")).andExpect(status().isBadRequest());
        var release = postData(endpoint + "/repo-pilot/rule-releases", "test-admin", map("targetBranch", "pilot-branch",
                "basedOnSnapshotId", null, "bindings", List.of(binding("TEST-01.marker", "4", "DEVELOPER", Map.of("marker", "blocked")))), 201);
        var accepted = postData(scans, "test-admin", Map.of(), 202);
        String runId = str(accepted, "runId");
        var run = waitRun(runId);
        String head = GitSnapshot.ref(REPO, "refs/heads/pilot-branch");
        assertThat(run).containsEntry("status", "COMPLETE").containsEntry("mrIid", null)
                .containsEntry("baseSha", GitSnapshot.ref(REPO, head + "^1")).containsEntry("headSha", head)
                .containsEntry("snapshotId", release.get("snapshotId")).containsEntry("createdFindingCount", 0);
        assertThat(objects(run.get("newHits"))).singleElement().satisfies(hit ->
                assertThat(hit).containsEntry("ruleId", "TEST-01.marker").containsEntry("findingDisposition", "NOT_DISPATCHED"));
        assertThat(objects(getData(scans, "test-admin").get("items"))).extracting(item -> item.get("runId")).containsExactly(runId);
        assertThat(objects(getData(endpoint + "/repo-pilot/merge-requests", "test-admin").get("items"))).isEmpty();
        mvc.perform(get("/api/v1/runs/" + runId).header("Authorization", "Bearer test-dev")).andExpect(status().isForbidden());
    }

    @Test void extensionRulesAndBusinessEvidenceUseTheSameReleaseRunAndFindingApis() throws Exception {
        var draft = getData(PREFIX + "/rule-draft?targetBranch=main", "test-admin");
        var catalog = objects(draft.get("catalog"));
        assertThat(catalog).anyMatch(r -> "TEST-01.marker".equals(r.get("ruleId")) && "3".equals(r.get("detectorVersion")));
        assertThat(catalog).anyMatch(r -> "TEST-02.scenario".equals(r.get("ruleId")) && r.containsKey("business"));
        var staticBinding = binding("TEST-01.marker", "4", "DEVELOPER", Map.of());
        var businessBinding = binding("TEST-02.scenario", "1", "PRODUCT", Map.of());
        var absent = binding("BR-05.mailbox-cross-store", "1", "PRODUCT", Map.of());
        var release = map("targetBranch", "main", "basedOnSnapshotId", draft.get("basedOnSnapshotId"),
                "bindings", List.of(staticBinding, businessBinding, absent));
        String endpoint = PREFIX + "/rule-releases";
        var preview = postData(endpoint + "/preview", "test-admin", release, 200);
        assertThat(objects(preview.get("conflicts"))).anyMatch(r -> "TEST-01.marker".equals(r.get("ruleId")));
        assertThat(objects(preview.get("rules"))).filteredOn(r -> "BR-05.mailbox-cross-store".equals(r.get("ruleId")))
                .flatExtracting(r -> objects(r.get("moduleReadiness"))).anyMatch(r -> "root".equals(r.get("moduleKey"))
                        && Boolean.FALSE.equals(r.get("canTrigger")) && r.get("reason").toString().contains("缺少检测器"));
        postData(endpoint, "test-admin", release, 400);
        staticBinding.put("parameters", map("marker", "blocked"));
        var published = postData(endpoint, "test-admin", release, 201);
        postData(endpoint, "test-admin", release, 409);
        var accepted = postData("/api/v1/demo/scan", "test-admin", Map.of(), 202);
        var run = waitRun(str(accepted, "runId"));
        assertThat(run).containsEntry("status", "PARTIAL").containsEntry("snapshotId", published.get("snapshotId"));
        assertThat(objects(run.get("newHits"))).extracting(r -> r.get("ruleId"))
                .containsExactlyInAnyOrder("TEST-01.marker", "TEST-02.scenario");
        assertThat(objects(run.get("coverage"))).anyMatch(r -> "BR-05.mailbox-cross-store".equals(r.get("ruleId"))
                && "NOT_COVERED".equals(r.get("status")));
        var dev = objects(getData("/api/v1/me/findings?repositoryId=repo-demo&recipientRole=DEVELOPER", "test-dev").get("items"));
        assertThat(dev).hasSize(1);
        assertThat(dev.get(0)).containsEntry("assigneeId", "demo-dev");
        var queue = objects(getData(PREFIX + "/findings?assignmentStatus=PENDING", "test-admin").get("items"));
        assertThat(queue).hasSize(1);
        var business = queue.get(0);
        assertThat(business).containsEntry("status", "NEEDS_VERIFICATION")
                .containsEntry("insufficientEvidenceReason", "缺少业务执行记录");
        String finding = "/api/v1/findings/" + business.get("findingId");
        mvc.perform(get(finding).header("Authorization", "Bearer test-dev")).andExpect(status().isForbidden());
        postData(finding + "/actions", "test-admin", map("action", "ASSIGN", "expectedVersion", business.get("version"),
                "targetUserId", "demo-dev", "note", "错误角色"), 400);
        var assigned = postData(finding + "/actions", "test-admin", map("action", "ASSIGN", "expectedVersion", business.get("version"),
                "targetUserId", "demo-product", "note", "由产品核对"), 200);
        assertThat(assigned).containsEntry("status", "NEEDS_VERIFICATION").containsEntry("assigneeId", "demo-product");
        assertThat(objects(getData("/api/v1/me/findings?repositoryId=repo-demo", "test-product").get("items"))).hasSize(1);
        var confirm = map("action", "CONFIRM_VERIFIED", "expectedVersion", assigned.get("version"),
                "reviewedHeadSha", run.get("baseSha"), "note", "实际重试记录 TEST-02");
        postData(finding + "/actions", "test-admin", confirm, 409);
        confirm.put("reviewedHeadSha", run.get("headSha"));
        var verified = postData(finding + "/actions", "test-admin", confirm, 200);
        assertThat(verified).containsEntry("status", "RESOLVED");
        assertThat(objects(verified.get("history"))).anyMatch(h -> "CONFIRM_VERIFIED".equals(h.get("action")) &&
                run.get("headSha").equals(h.get("headSha")) && published.get("snapshotId").equals(h.get("snapshotId")));
        var retried = postData(PREFIX + "/merge-requests/1/rescan", "test-admin", Map.of(), 202);
        waitRun(str(retried, "runId"));
        assertThat(getData(finding, "test-product")).containsEntry("status", "RESOLVED");

        Gate gate = new Gate(new CountDownLatch(1), new CountDownLatch(1));
        GATE.set(gate);
        var older = postData(PREFIX + "/merge-requests/1/rescan", "test-admin", Map.of(), 202);
        Map<String, Object> newer;
        try {
            assertThat(gate.entered.await(8, TimeUnit.SECONDS)).isTrue();
            Files.writeString(REPO.resolve("marker.txt"), "repaired\n");
            git(REPO, "add", "marker.txt");
            git(REPO, "commit", "-qm", "repair marker");
            newer = postData("/api/v1/demo/scan", "test-admin", Map.of(), 202);
        } finally {
            GATE.set(null);
            gate.release.countDown();
        }
        assertThat(waitRun(str(older, "runId"))).containsEntry("status", "SUPERSEDED");
        assertThat(waitRun(str(newer, "runId"))).containsEntry("status", "PARTIAL");
        assertThat(getData("/api/v1/findings/" + dev.get(0).get("findingId"), "test-dev"))
                .containsEntry("status", "RESOLVED").containsEntry("resolvedRunId", newer.get("runId"));
    }

    private Map<String, Object> binding(String rule, String version, String role, Map<String, Object> params) {
        return map("ruleId", rule, "ruleVersion", version, "moduleKey", "root", "enabled", true,
                "recipientRole", role, "parameters", params);
    }

    private Map<String, Object> postData(String path, String token, Object body, int expected) throws Exception {
        var res = mvc.perform(post(path).header("Authorization", "Bearer " + token).contentType("application/json")
                .content(json.writeValueAsBytes(body))).andExpect(status().is(expected)).andReturn().getResponse();
        return json.readValue(res.getContentAsByteArray(), new com.fasterxml.jackson.core.type.TypeReference<>() {});
    }

    private Map<String, Object> getData(String path, String token) throws Exception {
        var res = mvc.perform(get(path).header("Authorization", "Bearer " + token)).andExpect(status().isOk()).andReturn().getResponse();
        return json.readValue(res.getContentAsByteArray(), new com.fasterxml.jackson.core.type.TypeReference<>() {});
    }

    private Map<String, Object> waitRun(String id) throws Exception {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(25);
        while (System.nanoTime() < deadline) {
            var run = getData("/api/v1/runs/" + id, "test-admin");
            if (!Runs.ACTIVE.contains(run.get("status"))) return run;
            Thread.sleep(80);
        }
        throw new AssertionError("运行未结束：" + id);
    }

    private static Path repository() {
        try {
            Path repo = Files.createTempDirectory("procheck-extensions-");
            git(repo, "init", "-q", "-b", "main");
            git(repo, "config", "user.email", "demo-dev@example.test");
            git(repo, "config", "user.name", "demo-dev");
            git(repo, "config", "commit.gpgsign", "false");
            git(repo, "commit", "-qm", "base", "--allow-empty");
            git(repo, "switch", "-qc", "demo/review");
            Files.writeString(repo.resolve("marker.txt"), "blocked\n");
            git(repo, "add", "marker.txt");
            git(repo, "commit", "-qm", "add marker");
            git(repo, "branch", "pilot-branch");
            return repo;
        } catch (Exception e) { throw new IllegalStateException(e); }
    }

    private static void git(Path repo, String... args) throws IOException, InterruptedException {
        var command = new ArrayList<>(List.of("git", "-C", repo.toString()));
        command.addAll(List.of(args));
        var process = new ProcessBuilder(command).redirectErrorStream(true).start();
        var output = new String(process.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
        if (process.waitFor() != 0) throw new IllegalStateException(output);
    }

    @TestConfiguration
    static class Extensions {
        @Bean RuleCatalog testCatalog() { return new RuleCatalog("/rules/test-catalog.json"); }
        @Bean Detector marker() {
            return new Detector() {
                public String id() { return "test.marker"; }
                public String version() { return "3"; }
                public Result scan(Input input) {
                    Gate gate = GATE.get();
                    if (gate != null) {
                        gate.entered.countDown();
                        try {
                            if (!gate.release.await(10, TimeUnit.SECONDS)) throw new IllegalStateException("test gate timed out");
                        } catch (InterruptedException e) {
                            Thread.currentThread().interrupt();
                            throw new IllegalStateException(e);
                        }
                    }
                    return detect(input, input.parameters().get("marker").toString(), false);
                }
            };
        }
        @Bean BusinessDetector scenario() {
            return new BusinessDetector() {
                public String id() { return "test.business"; }
                public String version() { return "2"; }
                public Result scan(Input input) { return detect(input, "blocked", true); }
            };
        }
        private Result detect(Input input, String marker, boolean business) {
            Output output = new Output();
            String path = "marker.txt";
            if (input.paths().contains(path)) {
                var base = hits(input, path, input.git().base(), marker, business);
                var head = hits(input, path, input.git().head(), marker, business);
                output.compare(path, base, head);
            }
            return output.result();
        }
        private List<Hit> hits(Input input, String path, String revision, String marker, boolean business) {
            return input.git().read(revision, path).filter(text -> text.strip().equals(marker)).map(text -> {
                Evidence evidence = Review.evidence(revision, path, text, 1, 1, marker);
                return List.of(new Hit(marker, "扩展检测", "发现测试标记", "对照观察结果", List.of(evidence),
                        List.of(evidence), null, business ? "缺少业务执行记录" : null, Map.of()));
            }).orElse(List.of());
        }
    }
}
