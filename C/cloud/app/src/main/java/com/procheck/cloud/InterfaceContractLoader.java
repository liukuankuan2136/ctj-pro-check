package com.procheck.cloud;

import com.procheck.engine.Review.Detector;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.*;

/** 发现并解析外部契约目录；纯类，不依赖 Spring。 */
final class InterfaceContractLoader {
    record Limits(long maxFileBytes, int maxFiles, int maxInterfaces) {
        static Limits defaults() { return new Limits(1024 * 1024, 200, 500); }
    }

    record Result(InterfaceSnapshot snapshot, List<String> errors, List<String> warnings,
                  int contractFiles, int catalogFiles, Map<String, String> contentHashes) {
        boolean valid() { return errors.isEmpty() && snapshot != null; }
    }

    private final InterfaceContractParser parser;

    InterfaceContractLoader(Limits limits) {
        this.parser = new InterfaceContractParser(limits.maxFileBytes(), limits.maxInterfaces());
    }

    Result loadExternal(Path root, Limits limits, Set<String> builtInDetectorKeys,
                        Set<String> builtInCatalogDetectorKeys) {
        return loadExternal(root, null, limits, builtInDetectorKeys, builtInCatalogDetectorKeys);
    }

    Result loadExternal(Path root, Path scriptRoot, Limits limits, Set<String> builtInDetectorKeys,
                        Set<String> builtInCatalogDetectorKeys) {
        var errors = new ArrayList<String>();
        var warnings = new ArrayList<String>();
        if (!Files.isDirectory(root)) {
            errors.add(root + "：目录不存在或不可读");
            return new Result(null, errors, warnings, 0, 0, Map.of());
        }
        var contractPaths = new ArrayList<Path>();
        var catalogPaths = new ArrayList<Path>();
        try (var paths = Files.walk(root, 16)) {
            paths.filter(path -> Files.isRegularFile(path, LinkOption.NOFOLLOW_LINKS))
                    .filter(path -> !Files.isSymbolicLink(path))
                    .sorted()
                    .forEach(path -> {
                        String relative = relative(root, path);
                        if (relative.startsWith("rules/") && relative.endsWith(".json")) catalogPaths.add(path);
                        else if (!relative.startsWith("rules/")
                                && (relative.endsWith(".yml") || relative.endsWith(".yaml"))) contractPaths.add(path);
                    });
        } catch (IOException e) {
            errors.add(root + "：遍历失败 " + e.getMessage());
            return new Result(null, errors, warnings, 0, 0, Map.of());
        }
        if (contractPaths.size() + catalogPaths.size() > limits.maxFiles()) {
            errors.add(root + "：文件数量超过上限 " + limits.maxFiles());
            return new Result(null, errors, warnings, contractPaths.size(), catalogPaths.size(), Map.of());
        }
        if (contractPaths.isEmpty()) {
            errors.add(root + "：没有找到 .yml/.yaml 契约文件");
            return new Result(null, errors, warnings, 0, catalogPaths.size(), Map.of());
        }
        var contracts = new LinkedHashMap<String, byte[]>();
        var catalogs = new LinkedHashMap<String, byte[]>();
        for (Path path : contractPaths) read(path, relative(root, path), limits, contracts, errors);
        for (Path path : catalogPaths) read(path, relative(root, path), limits, catalogs, errors);
        if (!errors.isEmpty()) return new Result(null, errors, warnings, contracts.size(), catalogs.size(), Map.of());
        return build(contracts, catalogs, scriptRoot, limits,
                builtInDetectorKeys, builtInCatalogDetectorKeys, errors, warnings);
    }

    Result loadClasspathFallback() {
        var errors = new ArrayList<String>();
        var warnings = new ArrayList<String>();
        var contracts = new LinkedHashMap<String, byte[]>();
        var catalogs = new LinkedHashMap<String, byte[]>();
        byte[] index = resource("/interface-contracts/index.txt");
        if (index == null) errors.add("classpath:/interface-contracts/index.txt：缺少契约清单");
        else for (String name : new String(index, StandardCharsets.UTF_8).lines().map(String::strip).toList()) {
            if (name.isEmpty()) continue;
            String path = "/interface-contracts/" + name;
            if (name.contains("/") || name.contains("\\") || !(name.endsWith(".yml") || name.endsWith(".yaml"))
                    || contracts.containsKey("classpath:" + path)) {
                errors.add("契约清单名称无效或重复：" + name);
                continue;
            }
            byte[] contract = resource(path);
            if (contract == null) errors.add("classpath:" + path + "：未找到登记的契约");
            else contracts.put("classpath:" + path, contract);
        }
        if (contracts.isEmpty()) errors.add("classpath:/interface-contracts/：找不到契约资源");
        byte[] catalog = resource("/rules/interface-catalog.json");
        if (catalog == null) errors.add("classpath:/rules/interface-catalog.json：找不到资源");
        else catalogs.put("classpath:/rules/interface-catalog.json", catalog);
        if (!errors.isEmpty()) return new Result(null, errors, warnings, contracts.size(), catalogs.size(), Map.of());
        return build(contracts, catalogs, null, Limits.defaults(), Set.of(), Set.of(), errors, warnings);
    }

    private Result build(Map<String, byte[]> contracts, Map<String, byte[]> catalogs, Path scriptRoot,
                         Limits limits, Set<String> builtInDetectorKeys, Set<String> builtInCatalogDetectorKeys,
                         List<String> errors, List<String> warnings) {
        var detectors = new LinkedHashMap<String, Detector>();
        var infos = new ArrayList<InterfaceSnapshot.InterfaceInfo>();
        var scripts = new ArrayList<InterfaceSnapshot.ScriptInfo>();
        var hashes = new LinkedHashMap<String, String>();
        var origins = new LinkedHashMap<String, String>();
        var digests = new ArrayList<String>();

        for (var entry : contracts.entrySet()) {
            String source = entry.getKey();
            digests.add(source + ":" + sha256(entry.getValue()));
            try {
                for (var parsed : parser.parseContract(entry.getValue(), source, warnings)) {
                    String key = Rules.key(parsed.detector().id(), parsed.detector().version());
                    String previous = origins.putIfAbsent(key, source);
                    if (previous != null) {
                        errors.add(source + "：检测器 " + key + " 与 " + previous + " 重复");
                        continue;
                    }
                    detectors.put(key, parsed.detector());
                    infos.add(parsed.info());
                    hashes.put(key, parsed.contentHash());
                    for (var script : parsed.scripts()) {
                        var info = inspectScript(scriptRoot, parsed.interfaceId(), parsed.version(), script, limits);
                        scripts.add(info);
                        if (info.sha256() != null) {
                            digests.add("script:" + parsed.interfaceId() + "@" + parsed.version()
                                    + "#" + script.id() + ":" + info.sha256());
                        }
                        if (!"OK".equals(info.status())
                                && !(scriptRoot == null && "NOT_CONFIGURED".equals(info.status()))) {
                            warnings.add("接口 " + parsed.interfaceId() + "@" + parsed.version()
                                    + " 的脚本监控 " + script.id() + "：" + info.error());
                        }
                    }
                }
            } catch (RuntimeException e) {
                errors.add(message(e));
            }
        }

        var catalog = new LinkedHashMap<String, Map<String, Object>>();
        for (var entry : catalogs.entrySet()) {
            String source = entry.getKey();
            digests.add(source + ":" + sha256(entry.getValue()));
            try {
                for (var rule : parser.parseCatalog(entry.getValue(), source).rules().entrySet()) {
                    if (catalog.putIfAbsent(rule.getKey(), rule.getValue()) != null) {
                        errors.add(source + "：规则版本与已加载文件重复 " + rule.getKey());
                    }
                }
            } catch (RuntimeException e) {
                errors.add(message(e));
            }
        }
        if (!errors.isEmpty()) {
            return new Result(null, List.copyOf(errors), List.copyOf(warnings),
                    contracts.size(), catalogs.size(), Map.of());
        }

        var rulesByDetector = new LinkedHashMap<String, List<String>>();
        var externalCatalogDetectorKeys = new HashSet<String>();
        for (var entry : catalog.entrySet()) {
            String detectorKey = detectorKey(entry.getValue());
            if (detectorKey == null) continue;
            externalCatalogDetectorKeys.add(detectorKey);
            rulesByDetector.computeIfAbsent(detectorKey, ignored -> new ArrayList<>()).add(entry.getKey());
            if (!detectors.containsKey(detectorKey) && !builtInDetectorKeys.contains(detectorKey)) {
                warnings.add("规则 " + entry.getKey() + " 引用的检测器 " + detectorKey + " 没有对应接口契约");
            }
        }
        for (String detectorKey : detectors.keySet()) {
            if (!externalCatalogDetectorKeys.contains(detectorKey)
                    && !builtInCatalogDetectorKeys.contains(detectorKey)) {
                warnings.add("检测器 " + detectorKey + " 已加载，但规则目录没有匹配条目");
            }
        }

        var finalInfos = infos.stream().map(info -> new InterfaceSnapshot.InterfaceInfo(
                info.interfaceId(), info.version(), info.productId(), info.productName(),
                info.detectorId(), info.detectorVersion(), info.sourceFile(),
                List.copyOf(rulesByDetector.getOrDefault(
                        Rules.key(info.detectorId(), info.detectorVersion()), List.of())))).toList();
        Collections.sort(digests);
        var snapshot = new InterfaceSnapshot(Collections.unmodifiableMap(detectors),
                Collections.unmodifiableMap(catalog), finalInfos, List.copyOf(scripts),
                List.copyOf(warnings), sha256(String.join("\n", digests)));
        return new Result(snapshot, List.of(), List.copyOf(warnings),
                contracts.size(), catalogs.size(), Collections.unmodifiableMap(hashes));
    }

    private static InterfaceSnapshot.ScriptInfo inspectScript(
            Path scriptRoot, String interfaceId, String version,
            InterfaceContractParser.ScriptWatch script, Limits limits) {
        var affects = script.affects().stream().map(affect -> {
            var value = new LinkedHashMap<String, Object>();
            value.put("table", affect.table());
            if (!affect.keyColumns().isEmpty()) value.put("keyColumns", affect.keyColumns());
            if (affect.responseLocation() != null && !affect.responseLocation().isBlank()) {
                value.put("responseLocation", affect.responseLocation());
            }
            if (!affect.voucherTypes().isEmpty()) value.put("voucherTypes", affect.voucherTypes());
            return Collections.unmodifiableMap(value);
        }).toList();
        if (!"LOCAL_DIRECTORY".equals(script.source())) {
            return new InterfaceSnapshot.ScriptInfo(interfaceId, version, script.id(), script.source(),
                    script.file(), script.observation(), affects, "UNSUPPORTED", null, 0,
                    "当前只支持 LOCAL_DIRECTORY，GIT 源待接入");
        }
        if (scriptRoot == null) {
            return new InterfaceSnapshot.ScriptInfo(interfaceId, version, script.id(), script.source(),
                    script.file(), script.observation(), affects, "NOT_CONFIGURED", null, 0,
                    "未配置 procheck.script.dir");
        }
        Path root = scriptRoot.toAbsolutePath().normalize();
        Path file = root.resolve(script.file()).normalize();
        if (!file.startsWith(root) || Files.isSymbolicLink(file)) {
            return new InterfaceSnapshot.ScriptInfo(interfaceId, version, script.id(), script.source(),
                    script.file(), script.observation(), affects, "ERROR", null, 0,
                    "脚本路径必须位于 PROCHECK_SCRIPT_DIR 内且不能是符号链接");
        }
        if (!Files.isRegularFile(file, LinkOption.NOFOLLOW_LINKS)) {
            return new InterfaceSnapshot.ScriptInfo(interfaceId, version, script.id(), script.source(),
                    script.file(), script.observation(), affects, "MISSING", null, 0,
                    "脚本文件不存在");
        }
        try {
            long size = Files.size(file);
            if (size > limits.maxFileBytes()) {
                return new InterfaceSnapshot.ScriptInfo(interfaceId, version, script.id(), script.source(),
                        script.file(), script.observation(), affects, "ERROR", null, size,
                        "脚本超过大小上限 " + limits.maxFileBytes() + " 字节");
            }
            byte[] bytes = Files.readAllBytes(file);
            var tables = new HashSet<String>();
            script.affects().forEach(affect -> tables.add(affect.table()));
            var rows = ScriptSqlRows.parse(new String(bytes, StandardCharsets.UTF_8), tables);
            return new InterfaceSnapshot.ScriptInfo(interfaceId, version, script.id(), script.source(),
                    script.file(), script.observation(), affects, "OK", sha256(bytes), bytes.length, null, rows);
        } catch (IOException e) {
            return new InterfaceSnapshot.ScriptInfo(interfaceId, version, script.id(), script.source(),
                    script.file(), script.observation(), affects, "ERROR", null, 0,
                    "脚本读取失败：" + e.getMessage());
        }
    }

    private static String detectorKey(Map<String, Object> rule) {
        Object id = rule.get("detectorId");
        Object version = rule.get("detectorVersion");
        if (!(id instanceof String detectorId) || detectorId.isBlank()) return null;
        String text = version instanceof Number number ? String.valueOf(number.longValue())
                : version instanceof String string ? string : "1";
        return Rules.key(detectorId, text);
    }

    private static void read(Path path, String source, Limits limits,
                             Map<String, byte[]> target, List<String> errors) {
        try {
            long size = Files.size(path);
            if (size > limits.maxFileBytes()) {
                errors.add(source + "：超过大小上限 " + limits.maxFileBytes() + " 字节");
                return;
            }
            byte[] bytes = Files.readAllBytes(path);
            if (bytes.length > limits.maxFileBytes()) {
                errors.add(source + "：超过大小上限 " + limits.maxFileBytes() + " 字节");
                return;
            }
            target.put(source, bytes);
        } catch (IOException e) {
            errors.add(source + "：读取失败 " + e.getMessage());
        }
    }

    private static String relative(Path root, Path path) {
        return root.relativize(path).toString().replace('\\', '/');
    }

    private static byte[] resource(String name) {
        try (InputStream stream = InterfaceContractLoader.class.getResourceAsStream(name)) {
            return stream == null ? null : stream.readAllBytes();
        } catch (IOException e) {
            return null;
        }
    }

    private static String message(Throwable error) {
        return error.getMessage() == null ? error.getClass().getSimpleName() : error.getMessage();
    }

    private static String sha256(byte[] bytes) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    private static String sha256(String text) {
        return sha256(text.getBytes(StandardCharsets.UTF_8));
    }
}
