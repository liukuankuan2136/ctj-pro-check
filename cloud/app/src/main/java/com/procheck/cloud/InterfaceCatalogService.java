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
    private final String scriptDirectory;
    private final InterfaceContractLoader.Limits limits;
    private final InterfaceContractLoader loader;

    private volatile Loaded lastSuccess;
    private volatile Attempt lastAttempt;
    private volatile String lastFingerprint;
    private volatile Map<String, String> lastHashes = Map.of();
    private volatile Map<String, String> lastScriptHashes = Map.of();
    private volatile Map<String, Map<String, List<Map<String, String>>>> lastScriptRows = Map.of();
    private volatile List<Map<String, Object>> lastScriptChanges = List.of();

    InterfaceCatalogService(Rules rules, Environment env) {
        this.rules = rules;
        this.directory = text(env.getProperty("procheck.interface.dir"));
        this.scriptDirectory = text(env.getProperty("procheck.script.dir"));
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
                "scriptDirectory", scriptDirectory.isBlank() ? null : scriptDirectory,
                "loadedAt", success == null ? null : success.loadedAt(),
                "revision", success == null ? null : success.revision(),
                "contractFiles", success == null ? 0 : success.contractFiles(),
                "catalogFiles", success == null ? 0 : success.catalogFiles(),
                "interfaces", success == null ? List.of() : success.interfaces(),
                "scripts", success == null ? List.of() : success.scripts(),
                "scriptChanges", lastScriptChanges,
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
        var result = loader.loadExternal(Path.of(directory),
                scriptDirectory.isBlank() ? null : Path.of(scriptDirectory), limits,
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
        var scriptHashes = scriptHashes(result.snapshot());
        var scriptRows = scriptRows(result.snapshot());
        lastScriptChanges = changedScripts(result.snapshot(), scriptRows);
        lastScriptHashes = scriptHashes;
        lastScriptRows = scriptRows;
        lastSuccess = new Loaded("EXTERNAL", directory, Instant.now().toString(),
                result.snapshot().revision(), result.contractFiles(), result.catalogFiles(),
                interfaces(result.snapshot()), scripts(result.snapshot()), result.warnings());
        lastAttempt = new Attempt(Instant.now().toString(), true, List.of());
        log.info("接口契约热加载完成：source=EXTERNAL, contractFiles={}, catalogFiles={}, interfaces={}, scripts={}, revision={}",
                result.contractFiles(), result.catalogFiles(), result.snapshot().interfaces().size(),
                result.snapshot().scripts().size(), result.snapshot().revision());
        result.warnings().forEach(warning -> log.warn("接口契约告警：{}", warning));
        lastScriptChanges.forEach(change -> log.warn("接口脚本内容变化：{}", change));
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
        lastScriptHashes = Map.of();
        lastScriptRows = Map.of();
        lastScriptChanges = List.of();
        lastSuccess = new Loaded("CLASSPATH", null, Instant.now().toString(),
                result.snapshot().revision(), result.contractFiles(), result.catalogFiles(),
                interfaces(result.snapshot()), scripts(result.snapshot()), result.warnings());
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
        String contracts;
        try (var paths = Files.walk(Path.of(directory), 16)) {
            contracts = paths.filter(path -> Files.isRegularFile(path, LinkOption.NOFOLLOW_LINKS))
                    .filter(path -> !Files.isSymbolicLink(path))
                    .map(this::fingerprint)
                    .sorted()
                    .reduce("", (left, right) -> left + "\n" + right);
        } catch (IOException e) {
            return null;
        }
        return contracts + scriptFingerprint();
    }

    private String scriptFingerprint() {
        if (scriptDirectory.isBlank()) return "";
        try (var paths = Files.walk(Path.of(scriptDirectory), 16)) {
            return paths.filter(path -> Files.isRegularFile(path, LinkOption.NOFOLLOW_LINKS))
                    .filter(path -> !Files.isSymbolicLink(path))
                    .map(path -> {
                        try {
                            return scriptDirectory + "/" + Path.of(scriptDirectory).relativize(path)
                                    .toString().replace('\\', '/') + ":" + Files.size(path)
                                    + ":" + Files.getLastModifiedTime(path).toMillis();
                        } catch (IOException e) {
                            return path + ":?";
                        }
                    })
                    .sorted()
                    .reduce("", (left, right) -> left + "\n" + right);
        } catch (IOException e) {
            return "\nscripts:?";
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

    private static List<Map<String, Object>> scripts(InterfaceSnapshot snapshot) {
        return snapshot.scripts().stream().map(info -> Values.map(
                "interfaceId", info.interfaceId(),
                "interfaceVersion", info.interfaceVersion(),
                "watchId", info.watchId(),
                "source", info.source(),
                "file", info.file(),
                "observation", info.observation(),
                "affects", info.affects(),
                "status", info.status(),
                "sha256", info.sha256(),
                "size", info.size(),
                "rowCount", info.rows().values().stream().mapToInt(List::size).sum(),
                "tables", info.rows().keySet(),
                "error", info.error())).toList();
    }

    private static Map<String, String> scriptHashes(InterfaceSnapshot snapshot) {
        var result = new LinkedHashMap<String, String>();
        for (var info : snapshot.scripts()) {
            if (info.sha256() != null) {
                result.put(scriptKey(info), info.sha256());
            }
        }
        return Collections.unmodifiableMap(result);
    }

    private static Map<String, Map<String, List<Map<String, String>>>> scriptRows(InterfaceSnapshot snapshot) {
        var result = new LinkedHashMap<String, Map<String, List<Map<String, String>>>>();
        for (var info : snapshot.scripts()) {
            result.put(scriptKey(info), info.rows());
        }
        return Collections.unmodifiableMap(result);
    }

    private static String scriptKey(InterfaceSnapshot.ScriptInfo info) {
        return info.interfaceId() + "@" + info.interfaceVersion() + "#" + info.watchId();
    }

    private List<Map<String, Object>> changedScripts(
            InterfaceSnapshot snapshot, Map<String, Map<String, List<Map<String, String>>>> currentRows) {
        var changes = new ArrayList<Map<String, Object>>();
        for (var info : snapshot.scripts()) {
            String key = scriptKey(info);
            String previous = lastScriptHashes.get(key);
            if (previous == null) continue;
            String now = info.sha256();
            var before = lastScriptRows.getOrDefault(key, Map.of());
            var after = currentRows.getOrDefault(key, Map.of());
            if (Objects.equals(previous, now) && Objects.equals(before, after)) continue;
            int start = changes.size();
            if ("OK".equals(info.status())) {
                fieldChanges(changes, key, info, before, after);
            }
            if (changes.size() == start) {
                changes.add(Values.map(
                        "watch", key,
                        "file", info.file(),
                        "operation", "CONTENT_CHANGED",
                        "previous", previous,
                        "current", now,
                        "summary", "脚本内容变化，但不能从 INSERT 行提取字段差异"));
            }
        }
        return List.copyOf(changes);
    }

    private static void fieldChanges(List<Map<String, Object>> changes, String watch,
                                     InterfaceSnapshot.ScriptInfo info,
                                     Map<String, List<Map<String, String>>> before,
                                     Map<String, List<Map<String, String>>> after) {
        for (Map<String, Object> affect : info.affects()) {
            String table = Objects.toString(affect.get("table"), "").toUpperCase(Locale.ROOT);
            List<String> keys = keyColumns(affect);
            if (table.isBlank() || keys.isEmpty()) continue;
            var oldGroups = group(before.getOrDefault(table, List.of()), keys);
            var newGroups = group(after.getOrDefault(table, List.of()), keys);
            var allKeys = new LinkedHashSet<String>(oldGroups.keySet());
            allKeys.addAll(newGroups.keySet());
            for (String keyValue : allKeys) {
                var oldRows = oldGroups.getOrDefault(keyValue, List.of());
                var newRows = newGroups.getOrDefault(keyValue, List.of());
                int count = Math.max(oldRows.size(), newRows.size());
                for (int i = 0; i < count; i++) {
                    Map<String, String> oldRow = i < oldRows.size() ? oldRows.get(i) : null;
                    Map<String, String> newRow = i < newRows.size() ? newRows.get(i) : null;
                    if (oldRow != null && newRow != null && oldRow.equals(newRow)) continue;
                    String operation = oldRow == null ? "ADDED" : newRow == null ? "REMOVED" : "CHANGED";
                    Map<String, String> row = newRow != null ? newRow : oldRow;
                    var key = new LinkedHashMap<String, String>();
                    for (String column : keys) key.put(column, row.getOrDefault(column, ""));
                    changes.add(Values.map(
                            "watch", watch,
                            "table", table,
                            "operation", operation,
                            "key", key,
                            "voucherType", key.getOrDefault("VOU_TYPE", ""),
                            "responseLocation", affect.get("responseLocation"),
                            "before", oldRow,
                            "after", newRow,
                            "summary", operation + " " + table + " " + key));
                }
            }
        }
    }

    private static List<String> keyColumns(Map<String, Object> affect) {
        if (!(affect.get("keyColumns") instanceof List<?> raw)) return List.of();
        var result = new ArrayList<String>();
        for (Object item : raw) result.add(Objects.toString(item, "").toUpperCase(Locale.ROOT));
        return result;
    }

    private static Map<String, List<Map<String, String>>> group(
            List<Map<String, String>> rows, List<String> keys) {
        var result = new LinkedHashMap<String, List<Map<String, String>>>();
        for (var row : rows) {
            String key = String.join("|", keys.stream().map(column -> row.getOrDefault(column, "")).toList());
            result.computeIfAbsent(key, ignored -> new ArrayList<>()).add(row);
        }
        // INSERT 顺序不是业务语义；同一键的多行按内容排序后再比较，避免重排被误报为字段变化。
        result.values().forEach(rowsOfKey -> rowsOfKey.sort(Comparator.comparing(Object::toString)));
        return result;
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
                          List<Map<String, Object>> interfaces, List<Map<String, Object>> scripts,
                          List<String> warnings) { }

    private record Attempt(String at, boolean ok, List<String> errors) { }
}
