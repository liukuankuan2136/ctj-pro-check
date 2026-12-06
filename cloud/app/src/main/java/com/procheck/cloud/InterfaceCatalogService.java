package com.procheck.cloud;

import jakarta.annotation.PostConstruct;
import java.io.IOException;
import java.nio.file.*;
import java.time.Instant;
import java.util.*;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.core.env.Environment;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** 加载外部接口契约和接口规则，按固定周期原子替换；失败时保留上一份可用快照。 */
@Component
final class InterfaceCatalogService {
    private static final Logger log = LoggerFactory.getLogger(InterfaceCatalogService.class);

    private final Rules rules;
    private final String directory;
    private final InterfaceContractLoader.Limits limits;
    private final InterfaceContractLoader loader;

    private volatile Loaded lastSuccess;
    private volatile Attempt lastAttempt;
    private volatile String lastFingerprint;
    private volatile Map<String, String> lastHashes = Map.of();

    InterfaceCatalogService(Rules rules, Environment env) {
        this.rules = rules;
        this.directory = text(env.getProperty("procheck.interface.dir"));
        this.limits = new InterfaceContractLoader.Limits(
                number(env, "procheck.interface.max-file-bytes", 1024 * 1024),
                (int) number(env, "procheck.interface.max-files", 200),
                (int) number(env, "procheck.interface.max-interfaces", 500));
        this.loader = new InterfaceContractLoader(limits);
    }

    @PostConstruct
    void loadAtStartup() {
        try {
            refresh();
        } catch (RuntimeException e) {
            recordFailure(List.of(message(e)));
        }
    }

    @Scheduled(fixedDelayString = "${procheck.interface.scan-interval-ms:60000}")
    void scheduledReload() {
        if (directory.isBlank()) return;
        try {
            refresh();
        } catch (RuntimeException e) {
            recordFailure(List.of(message(e)));
        }
    }

    synchronized void reloadNow() {
        refresh();
    }

    Map<String, Object> status() {
        var success = lastSuccess;
        var attempt = lastAttempt;
        return Values.map(
                "configured", !directory.isBlank(),
                "source", success == null ? null : success.source(),
                "directory", directory.isBlank() ? null : directory,
                "loadedAt", success == null ? null : success.loadedAt(),
                "revision", success == null ? null : success.revision(),
                "contractFiles", success == null ? 0 : success.contractFiles(),
                "catalogFiles", success == null ? 0 : success.catalogFiles(),
                "interfaces", success == null ? List.of() : success.interfaces(),
                "warnings", success == null ? List.of() : success.warnings(),
                "lastAttemptAt", attempt == null ? null : attempt.at(),
                "lastAttemptOk", attempt != null && attempt.ok(),
                "errors", attempt == null ? List.of() : attempt.errors());
    }

    private synchronized void refresh() {
        if (directory.isBlank()) {
            if (lastSuccess == null) installClasspathFallback();
            return;
        }
        String fingerprint = fingerprint();
        if (lastSuccess != null && fingerprint != null && fingerprint.equals(lastFingerprint)) return;
        var result = loader.loadExternal(Path.of(directory), limits,
                rules.staticDetectorKeys(), rules.builtInCatalogDetectorKeys());
        if (!result.valid()) {
            recordFailure(result.errors().isEmpty() ? List.of("接口契约加载失败") : result.errors());
            return;
        }
        var changed = changedVersions(result.contentHashes());
        if (!changed.isEmpty()) {
            recordFailure(changed);
            return;
        }
        try {
            rules.installInterfaceSnapshot(result.snapshot());
        } catch (RuntimeException e) {
            recordFailure(List.of(message(e)));
            return;
        }
        lastFingerprint = fingerprint;
        lastHashes = result.contentHashes();
        lastSuccess = new Loaded("EXTERNAL", directory, Instant.now().toString(),
                result.snapshot().revision(), result.contractFiles(), result.catalogFiles(),
                interfaces(result.snapshot()), result.warnings());
        lastAttempt = new Attempt(Instant.now().toString(), true, List.of());
        log.info("接口契约热加载完成：source=EXTERNAL, contractFiles={}, catalogFiles={}, interfaces={}, revision={}",
                result.contractFiles(), result.catalogFiles(), result.snapshot().interfaces().size(),
                result.snapshot().revision());
        result.warnings().forEach(warning -> log.warn("接口契约告警：{}", warning));
    }

    private void installClasspathFallback() {
        var result = loader.loadClasspathFallback();
        if (!result.valid()) {
            recordFailure(result.errors().isEmpty() ? List.of("classpath 接口契约加载失败") : result.errors());
            return;
        }
        try {
            rules.installInterfaceSnapshot(result.snapshot());
        } catch (RuntimeException e) {
            recordFailure(List.of(message(e)));
            return;
        }
        lastHashes = result.contentHashes();
        lastSuccess = new Loaded("CLASSPATH", null, Instant.now().toString(),
                result.snapshot().revision(), result.contractFiles(), result.catalogFiles(),
                interfaces(result.snapshot()), result.warnings());
        lastAttempt = new Attempt(Instant.now().toString(), true, List.of());
        log.info("接口契约加载完成：source=CLASSPATH, interfaces={}, revision={}",
                result.snapshot().interfaces().size(), result.snapshot().revision());
        result.warnings().forEach(warning -> log.warn("接口契约告警：{}", warning));
    }

    private List<String> changedVersions(Map<String, String> hashes) {
        var changed = new ArrayList<String>();
        for (var entry : hashes.entrySet()) {
            String previous = lastHashes.get(entry.getKey());
            if (previous != null && !previous.equals(entry.getValue())) {
                changed.add(entry.getKey() + " 的同一版本内容发生变化，请升级接口 version 后再加载");
            }
        }
        return List.copyOf(changed);
    }

    private void recordFailure(List<String> errors) {
        lastAttempt = new Attempt(Instant.now().toString(), false, List.copyOf(errors));
        log.error("接口契约加载失败，保留上一份有效快照：{}", String.join("；", errors));
    }

    private String fingerprint() {
        try (var paths = Files.walk(Path.of(directory), 16)) {
            return paths.filter(path -> Files.isRegularFile(path, LinkOption.NOFOLLOW_LINKS))
                    .filter(path -> !Files.isSymbolicLink(path))
                    .map(this::fingerprint)
                    .sorted()
                    .reduce("", (left, right) -> left + "\n" + right);
        } catch (IOException e) {
            return null;
        }
    }

    private String fingerprint(Path path) {
        try {
            return directory + "/" + Path.of(directory).relativize(path).toString().replace('\\', '/')
                    + ":" + Files.size(path) + ":" + Files.getLastModifiedTime(path).toMillis();
        } catch (IOException e) {
            return path + ":?";
        }
    }

    private static List<Map<String, Object>> interfaces(InterfaceSnapshot snapshot) {
        return snapshot.interfaces().stream().map(info -> Values.map(
                "interfaceId", info.interfaceId(),
                "version", info.version(),
                "productId", info.productId(),
                "productName", info.productName(),
                "detectorId", info.detectorId(),
                "detectorVersion", info.detectorVersion(),
                "sourceFile", info.sourceFile(),
                "catalogRules", info.catalogRules())).toList();
    }

    private static String text(String value) {
        return value == null ? "" : value.strip();
    }

    private static long number(Environment env, String key, long fallback) {
        try {
            String value = env.getProperty(key);
            return value == null || value.isBlank() ? fallback : Long.parseLong(value.strip());
        } catch (NumberFormatException e) {
            return fallback;
        }
    }

    private static String message(Throwable error) {
        return error.getMessage() == null ? error.getClass().getSimpleName() : error.getMessage();
    }

    private record Loaded(String source, String directory, String loadedAt, String revision,
                          int contractFiles, int catalogFiles,
                          List<Map<String, Object>> interfaces, List<String> warnings) { }

    private record Attempt(String at, boolean ok, List<String> errors) { }
}
