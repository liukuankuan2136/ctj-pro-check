package com.procheck.cloud;

import jakarta.annotation.PreDestroy;
import org.springframework.stereotype.Service;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import java.util.concurrent.*;
import java.util.function.Consumer;
import org.slf4j.LoggerFactory;

import static com.procheck.cloud.Values.*;

/** One bounded worker, separate from the MR queue. Never build candidate code in the service. */
@Service
final class GraphJobs {
    private final Datastore db;
    private final String repository;
    private final Path policy;
    private final ScheduledExecutorService executor = Executors.newSingleThreadScheduledExecutor(
            task -> new Thread(task, "procheck-graph"));
    private final Semaphore slots = new Semaphore(13);
    private final int waitSeconds;

    GraphJobs(Datastore db) throws IOException {
        this.db = db;
        String configured = System.getenv("PROCHECK_GRAPH_POLICY");
        policy = configured == null || configured.isBlank() ? null : Path.of(configured).toAbsolutePath();
        repository = policy == null ? null : required(db.parse(Files.readString(policy)), "repositoryId");
        waitSeconds = Integer.parseInt(System.getenv().getOrDefault("PROCHECK_GRAPH_WAIT_SECONDS", "300"));
    }

    @PreDestroy void close() { executor.shutdownNow(); }

    boolean applies(Map<String, Object> run) {
        return repository != null && repository.equals(run.get("repositoryId")) && run.get("mrIid") != null
                && Set.of("COMPLETE", "PARTIAL").contains(run.get("status"));
    }

    void submit(Map<String, Object> run, Consumer<Map<String, Object>> save) {
        if (!slots.tryAcquire()) {
            save.accept(map("status", "BUSY"));
            return;
        }
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(waitSeconds);
        executor.execute(() -> attempt(run, save, deadline));
    }

    private void attempt(Map<String, Object> run, Consumer<Map<String, Object>> save, long deadline) {
        Map<String, Object> result;
        try {
            result = analyze(run);
            // Builds may finish after the webhook. Yield the worker to other MRs between attempts.
            if ("MISSING_ARTIFACT".equals(result.get("status")) && System.nanoTime() < deadline) {
                executor.schedule(() -> attempt(run, save, deadline), 10, TimeUnit.SECONDS);
                return;
            }
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
            return;
        } catch (IOException | RuntimeException ex) {
            LoggerFactory.getLogger(GraphJobs.class).warn("Graph task failed for {}", run.get("runId"), ex);
            result = map("status", "ERROR");
        }
        slots.release();
        save.accept(result);
    }

    private Map<String, Object> analyze(Map<String, Object> run) throws IOException, InterruptedException {
        var active = objects(run.get("coverage")).stream()
                .filter(c -> "READY".equals(c.get("activationStatus")))
                .map(c -> Arrays.asList(c.get("ruleId"), c.get("ruleVersion"), c.get("detectorId"), c.get("detectorVersion")))
                .distinct().toList();
        var output = Files.createTempFile("mr-graph-", ".json");
        try {
            var builder = new ProcessBuilder(System.getenv().getOrDefault("PROCHECK_GRAPH_PYTHON", "python"),
                    "-E", "-s", System.getenv("PROCHECK_GRAPH_WORKER"), policy.toString(),
                    System.getenv("PROCHECK_GRAPH_ARTIFACTS"), repository,
                    required(run, "baseSha"), required(run, "headSha"), output.toString());
            builder.environment().keySet().removeIf(k -> !Set.of("PATH", "JAVA_HOME", "TEMP", "TMP",
                    "TMPDIR", "SYSTEMROOT", "WINDIR", "LANG", "HOME").contains(k.toUpperCase(Locale.ROOT)));
            Process process = builder.redirectOutput(ProcessBuilder.Redirect.DISCARD)
                    .redirectError(ProcessBuilder.Redirect.DISCARD).start();
            try {
                try (var stdin = process.getOutputStream()) {
                    stdin.write(db.encode(active).getBytes(java.nio.charset.StandardCharsets.UTF_8));
                }
                if (!process.waitFor(510, TimeUnit.SECONDS)) return map("status", "TIMEOUT");
                if (process.exitValue() != 0 || Files.size(output) > 2_000_000) return map("status", "ERROR");
                return db.parse(Files.readString(output));
            } finally {
                if (process.isAlive()) {
                    process.descendants().forEach(ProcessHandle::destroyForcibly);
                    process.destroyForcibly();
                }
            }
        } finally {
            Files.deleteIfExists(output);
        }
    }
}
