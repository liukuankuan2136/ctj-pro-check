package com.procheck.cloud;

import com.fasterxml.jackson.core.JsonFactory;
import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.core.StreamReadConstraints;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.json.JsonMapper;
import com.procheck.engine.InterfaceChangeDetector;
import com.procheck.engine.InterfaceChangeDetector.Watch;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.*;
import org.yaml.snakeyaml.LoaderOptions;
import org.yaml.snakeyaml.Yaml;
import org.yaml.snakeyaml.constructor.SafeConstructor;
import org.yaml.snakeyaml.error.YAMLException;

/** 解析单个契约或规则文件；只返回数据，不注册，方便按文件报告错误。 */
final class InterfaceContractParser {
    private static final int MAX_ATTRIBUTES = 20;
    private static final int MAX_STRING = 200;
    private static final int MAX_SCRIPT_WATCHES = 20;
    private static final int MAX_RELATED_SYMBOLS = 20;
    private static final int MAX_AFFECTS = 50;
    private static final int MAX_VOUCHER_TYPES = 100;

    private final long maxFileBytes;
    private final int maxInterfaces;
    private final ObjectMapper json;

    InterfaceContractParser(long maxFileBytes, int maxInterfaces) {
        this.maxFileBytes = maxFileBytes;
        this.maxInterfaces = maxInterfaces;
        var factory = JsonFactory.builder().streamReadConstraints(StreamReadConstraints.builder()
                .maxStringLength((int) Math.min(maxFileBytes, Integer.MAX_VALUE))
                .maxNestingDepth(40).build()).build();
        this.json = JsonMapper.builder(factory).build();
        this.json.enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION);
    }

    record ParsedContract(String interfaceId, String version, InterfaceChangeDetector detector,
                          InterfaceSnapshot.InterfaceInfo info, String contentHash,
                          List<ScriptWatch> scripts) { }

    record ScriptWatch(String id, String source, String file, String observation, List<Affect> affects) { }

    record Affect(String table, List<String> keyColumns, String responseLocation, List<String> voucherTypes) { }

    record ParsedCatalog(Map<String, Map<String, Object>> rules) { }

    List<ParsedContract> parseContract(byte[] bytes, String source, List<String> warnings) {
        checkSize(bytes, source);
        Map<String, Object> root = yaml(bytes, source);
        if (!(root.get("formatVersion") instanceof Number number) || number.longValue() != 1) {
            throw invalid(source, "formatVersion 必须为 1");
        }
        Map<String, Object> sourceInfo = optionalObject(root.get("source"), source + ".source");
        String defaultProduct = str(sourceInfo, "product");
        List<Map<String, Object>> interfaces = objects(root.get("interfaces"), source + ".interfaces");
        if (interfaces.isEmpty()) throw invalid(source, "没有 interfaces");
        if (interfaces.size() > maxInterfaces) throw invalid(source, "接口数量超过上限 " + maxInterfaces);
        var parsed = new ArrayList<ParsedContract>();
        for (int i = 0; i < interfaces.size(); i++) {
            var item = parseInterface(interfaces.get(i), defaultProduct, source, warnings, i);
            if (item != null) parsed.add(item);
        }
        return List.copyOf(parsed);
    }

    ParsedCatalog parseCatalog(byte[] bytes, String source) {
        checkSize(bytes, source);
        Map<String, Object> root;
        try {
            root = json.readValue(bytes, new TypeReference<>() { });
        } catch (Exception e) {
            throw invalid(source, "JSON 解析失败：" + e.getMessage());
        }
        var parsed = new LinkedHashMap<String, Map<String, Object>>();
        List<Map<String, Object>> rules = objects(root.get("rules"), source + ".rules");
        for (int i = 0; i < rules.size(); i++) {
            Map<String, Object> rule = rules.get(i);
            String where = source + " rules[" + i + "]";
            String ruleId = required(rule, "ruleId", where);
            String ruleVersion = version(rule.get("ruleVersion"), where + ".ruleVersion");
            String detectorId = required(rule, "detectorId", where);
            String detectorVersion = version(rule.get("detectorVersion"), where + ".detectorVersion");
            String ruleSource = str(rule, "source");
            var normalized = new LinkedHashMap<>(rule);
            if (ruleSource == null && detectorId.startsWith(InterfaceChangeDetector.TRIGGER_TYPE + ".")) {
                normalized.put("source", "INTERFACE_IMPACT");
            } else if (!"INTERFACE_IMPACT".equals(ruleSource)) {
                throw invalid(where, "外部规则只允许 source: INTERFACE_IMPACT");
            }
            String key = Rules.key(ruleId, ruleVersion);
            if (parsed.putIfAbsent(key, Collections.unmodifiableMap(normalized)) != null) {
                throw invalid(where, "规则版本重复 " + key);
            }
        }
        return new ParsedCatalog(Collections.unmodifiableMap(parsed));
    }

    private ParsedContract parseInterface(Map<String, Object> raw, String defaultProduct,
                                          String source, List<String> warnings, int index) {
        String where = source + " interfaces[" + index + "]";
        if (raw.get("enabled") != null && !(raw.get("enabled") instanceof Boolean)) {
            throw invalid(where, "enabled 必须是布尔值");
        }
        if (Boolean.FALSE.equals(raw.get("enabled"))) return null;
        String interfaceId = required(raw, "id", where);
        if (!interfaceId.matches("[A-Za-z0-9][A-Za-z0-9._-]{0,200}")) throw invalid(where, "id 格式不合法");
        String version = version(raw.get("version"), where + ".version");
        String title = str(raw, "title");
        Map<String, Object> product = optionalObject(raw.get("product"), where + ".product");
        String productId = firstNonBlank(str(product, "id"), defaultProduct, "UNKNOWN");
        String productName = firstNonBlank(str(product, "name"), defaultProduct, "未标注产品线");
        Map<String, Object> endpoint = optionalObject(raw.get("endpoint"), where + ".endpoint");
        String method = required(endpoint, "method", where + ".endpoint");
        String path = required(endpoint, "path", where + ".endpoint");

        var enabled = new ArrayList<Map<String, Object>>();
        for (var trigger : objects(raw.get("alertTriggers"), where + ".alertTriggers")) {
            if (InterfaceChangeDetector.TRIGGER_TYPE.equals(str(trigger, "type"))
                    && Boolean.TRUE.equals(trigger.get("enabled"))) enabled.add(trigger);
        }
        if (enabled.isEmpty()) {
            warnings.add(where + "（" + interfaceId + "）：没有启用的 mr-code-change 触发器，已跳过");
            return null;
        }
        if (enabled.size() > 1) {
            warnings.add(where + "（" + interfaceId + "）：存在多个启用的 mr-code-change 触发器，使用第一个");
        }
        Map<String, Object> trigger = enabled.get(0);
        String triggerId = required(trigger, "id", where + ".alertTriggers");
        String scope = required(trigger, "scope", where + ".alertTriggers");
        List<Map<String, Object>> rawWatches = objects(raw.get(scope), where + "." + scope);
        if (rawWatches.isEmpty()) throw invalid(where, scope + " 不能为空");
        var watches = new ArrayList<Watch>();
        for (int i = 0; i < rawWatches.size(); i++) {
            watches.add(watch(rawWatches.get(i), where + "." + scope + "[" + i + "]"));
        }
        var detector = new InterfaceChangeDetector(interfaceId, version, triggerId,
                method + " " + path, title, productId, productName, watches, trackedFields(raw, where),
                relatedSymbols(raw.get("relatedSymbols"), where));
        String detectorId = detector.id();
        var info = new InterfaceSnapshot.InterfaceInfo(interfaceId, version, productId, productName,
                detectorId, version, source, List.of());
        return new ParsedContract(interfaceId, version, detector, info, sha256(raw.toString()),
                scriptWatches(raw.get("scriptWatch"), where));
    }

    private Watch watch(Map<String, Object> raw, String where) {
        String file = required(raw, "file", where);
        if (file.startsWith("/") || file.contains("\\")
                || Arrays.stream(file.split("/")).anyMatch(".."::equals)) {
            throw invalid(where, "file 必须是仓库相对路径");
        }
        String symbol = required(raw, "symbol", where);
        String observation = required(raw, "observation", where);
        String responseLocation = str(raw, "responseLocation");
        String responseLocationLabel = str(raw, "responseLocationLabel");
        return new Watch(file, symbol, observation, responseLocation,
                responseLocationLabel, attributes(raw.get("attributes"), where));
    }

    /**
     * 关联符号用于给模型补上下文。它不参与触发判断，只声明“看这个变更时需要一起看哪些代码”，
     * 因此缺文件不会让契约失效，只会在预警里标记上下文缺失并降低置信度。
     */
    private List<InterfaceChangeDetector.Related> relatedSymbols(Object raw, String where) {
        if (raw == null) return List.of();
        String at = where + ".relatedSymbols";
        List<Map<String, Object>> items = objects(raw, at);
        if (items.size() > MAX_RELATED_SYMBOLS) throw invalid(at, "关联符号不能超过 " + MAX_RELATED_SYMBOLS + " 项");
        var result = new ArrayList<InterfaceChangeDetector.Related>();
        var seen = new HashSet<String>();
        for (int i = 0; i < items.size(); i++) {
            String itemWhere = at + "[" + i + "]";
            Map<String, Object> item = items.get(i);
            String file = required(item, "file", itemWhere);
            relativeFile(file, itemWhere);
            String symbol = required(item, "symbol", itemWhere);
            String relation = firstNonBlank(str(item, "relation"), "RELATED");
            if (!Set.of("RESPONSE_MODEL", "REQUEST_DTO", "CALLER", "CALLEE", "PAYLOAD", "RELATED").contains(relation)) {
                throw invalid(itemWhere, "relation 只支持 RESPONSE_MODEL/REQUEST_DTO/CALLER/CALLEE/PAYLOAD/RELATED");
            }
            if (!seen.add(file + "#" + symbol)) throw invalid(itemWhere, "关联符号重复 " + symbol);
            result.add(new InterfaceChangeDetector.Related(file, symbol, relation));
        }
        return List.copyOf(result);
    }

    /**
     * 脚本依赖只做登记和校验；实际读取本地文件或 Git 版本由加载器完成。
     * 这样契约可以先按 LOCAL_DIRECTORY 写，迁移 Git 时只换 source，不用重写接口清单。
     */
    private List<ScriptWatch> scriptWatches(Object raw, String where) {
        if (raw == null) return List.of();
        String at = where + ".scriptWatch";
        List<Map<String, Object>> items = objects(raw, at);
        if (items.size() > MAX_SCRIPT_WATCHES) throw invalid(at, "脚本监控不能超过 " + MAX_SCRIPT_WATCHES + " 项");
        var seen = new HashSet<String>();
        var result = new ArrayList<ScriptWatch>();
        for (int i = 0; i < items.size(); i++) {
            String itemWhere = at + "[" + i + "]";
            Map<String, Object> item = items.get(i);
            String id = required(item, "id", itemWhere);
            if (!seen.add(id)) throw invalid(itemWhere, "脚本监控 id 重复 " + id);
            String source = firstNonBlank(str(item, "source"), "LOCAL_DIRECTORY");
            if (!Set.of("LOCAL_DIRECTORY", "GIT").contains(source)) {
                throw invalid(itemWhere, "source 只支持 LOCAL_DIRECTORY 或 GIT");
            }
            String file = required(item, "file", itemWhere);
            relativeFile(file, itemWhere);
            String observation = required(item, "observation", itemWhere);
            result.add(new ScriptWatch(id, source, file, observation, affects(item.get("affects"), itemWhere)));
        }
        return List.copyOf(result);
    }

    private List<Affect> affects(Object raw, String where) {
        if (raw == null) return List.of();
        String at = where + ".affects";
        List<Map<String, Object>> items = objects(raw, at);
        if (items.size() > MAX_AFFECTS) throw invalid(at, "affects 不能超过 " + MAX_AFFECTS + " 项");
        var result = new ArrayList<Affect>();
        for (int i = 0; i < items.size(); i++) {
            String itemWhere = at + "[" + i + "]";
            Map<String, Object> item = items.get(i);
            String table = required(item, "table", itemWhere);
            if (!table.matches("[A-Za-z0-9_]{1,80}")) throw invalid(itemWhere, "table 必须是表名");
            List<String> keys = stringList(item.get("keyColumns"), itemWhere + ".keyColumns");
            if (keys.stream().anyMatch(key -> !key.matches("[A-Za-z0-9_]{1,80}"))) {
                throw invalid(itemWhere, "keyColumns 必须是列名");
            }
            List<String> voucherTypes = stringList(item.get("voucherTypes"), itemWhere + ".voucherTypes");
            if (voucherTypes.size() > MAX_VOUCHER_TYPES) {
                throw invalid(itemWhere, "voucherTypes 不能超过 " + MAX_VOUCHER_TYPES + " 项");
            }
            if (voucherTypes.stream().anyMatch(type -> !type.matches("[A-Za-z0-9._-]{1,32}"))) {
                throw invalid(itemWhere, "voucherTypes 包含无效的凭证类型");
            }
            result.add(new Affect(table, keys, str(item, "responseLocation"), voucherTypes));
        }
        return List.copyOf(result);
    }

    private static List<String> stringList(Object raw, String where) {
        if (raw == null) return List.of();
        if (!(raw instanceof List<?> list)) throw invalid(where, "需要字符串列表");
        var result = new ArrayList<String>(list.size());
        for (Object item : list) {
            String text = item instanceof String value ? value
                    : item instanceof Number number ? String.valueOf(number) : null;
            if (text == null || text.isBlank() || text.length() > MAX_STRING) {
                throw invalid(where, "列表项必须是非空短字符串");
            }
            result.add(text.strip());
        }
        return List.copyOf(result);
    }

    private static void relativeFile(String file, String where) {
        if (file.startsWith("/") || file.contains("\\")
                || Arrays.stream(file.split("/")).anyMatch(".."::equals)) {
            throw invalid(where, "file 必须是相对路径");
        }
    }

    /** 契约声明的响应字段；以前没有代码读取 shape，这里作为接口事实提供给预警。 */
    private Map<String, String> trackedFields(Map<String, Object> raw, String where) {
        Map<String, Object> shape = optionalObject(raw.get("shape"), where + ".shape");
        Map<String, Object> response = optionalObject(shape.get("response"), where + ".shape.response");
        Map<String, Object> tracked = optionalObject(response.get("trackedFields"), where + ".shape.response.trackedFields");
        if (tracked.size() > 50) throw invalid(where, "trackedFields 不能超过 50 项");
        var result = new LinkedHashMap<String, String>();
        for (var entry : tracked.entrySet()) {
            result.put(entry.getKey(), entry.getValue() == null ? "" : String.valueOf(entry.getValue()));
        }
        return result;
    }

    private Map<String, String> attributes(Object raw, String where) {
        if (raw == null) return Map.of();
        Map<String, Object> values = object(raw, where + ".attributes");
        if (values.size() > MAX_ATTRIBUTES) throw invalid(where, "attributes 不能超过 " + MAX_ATTRIBUTES + " 项");
        var result = new LinkedHashMap<String, String>();
        for (var entry : values.entrySet()) {
            if (entry.getValue() instanceof Map || entry.getValue() instanceof List) {
                throw invalid(where, "attributes 的值必须是标量");
            }
            String key = entry.getKey();
            String value = entry.getValue() == null ? "" : String.valueOf(entry.getValue());
            if (key == null || key.isBlank() || key.length() > MAX_STRING || value.length() > MAX_STRING) {
                throw invalid(where, "attributes 的键或值无效");
            }
            result.put(key, value);
        }
        return result;
    }

    private Map<String, Object> yaml(byte[] bytes, String source) {
        var options = new LoaderOptions();
        options.setAllowDuplicateKeys(false);
        options.setCodePointLimit((int) Math.min(maxFileBytes, Integer.MAX_VALUE));
        options.setNestingDepthLimit(40);
        options.setMaxAliasesForCollections(20);
        options.setAllowRecursiveKeys(false);
        Object loaded;
        try {
            loaded = new Yaml(new SafeConstructor(options)).load(new String(bytes, StandardCharsets.UTF_8));
        } catch (YAMLException e) {
            throw invalid(source, "YAML 解析失败：" + e.getMessage());
        }
        return object(normalize(loaded, source), source);
    }

    private static Object normalize(Object value, String where) {
        if (value == null || value instanceof String || value instanceof Number || value instanceof Boolean) {
            return value;
        }
        if (value instanceof Map<?, ?> map) {
            var result = new LinkedHashMap<String, Object>();
            for (var entry : map.entrySet()) {
                if (!(entry.getKey() instanceof String key)) throw invalid(where, "键必须是字符串");
                result.put(key, normalize(entry.getValue(), where));
            }
            return result;
        }
        if (value instanceof List<?> list) {
            return list.stream().map(item -> normalize(item, where)).toList();
        }
        throw invalid(where, "不支持的值类型 " + value.getClass().getSimpleName());
    }

    private void checkSize(byte[] bytes, String source) {
        if (bytes.length > maxFileBytes) throw invalid(source, "文件超过大小上限 " + maxFileBytes + " 字节");
    }

    private static String version(Object raw, String where) {
        if (raw instanceof String text && !text.isBlank()) return text.strip();
        if (raw instanceof Number number && !(number instanceof Double) && !(number instanceof Float)) {
            return String.valueOf(number.longValue());
        }
        throw invalid(where, "版本必填且必须是字符串或整数");
    }

    private static String required(Map<String, Object> data, String key, String where) {
        String value = str(data, key);
        if (value == null || value.isBlank()) throw invalid(where, "缺少 " + key);
        return value.strip();
    }

    private static String str(Map<String, Object> data, String key) {
        return data.get(key) instanceof String value ? value : null;
    }

    private static String firstNonBlank(String... values) {
        for (String value : values) if (value != null && !value.isBlank()) return value.strip();
        return "";
    }

    private static Map<String, Object> optionalObject(Object raw, String where) {
        return raw == null ? Map.of() : object(raw, where);
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> object(Object raw, String where) {
        if (raw instanceof Map<?, ?> map) return (Map<String, Object>) map;
        throw invalid(where, "需要对象");
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> objects(Object raw, String where) {
        if (!(raw instanceof List<?> list)) throw invalid(where, "需要对象列表");
        var result = new ArrayList<Map<String, Object>>(list.size());
        for (Object item : list) {
            if (!(item instanceof Map<?, ?> map)) throw invalid(where, "列表项必须是对象");
            result.add((Map<String, Object>) map);
        }
        return result;
    }

    private static IllegalArgumentException invalid(String where, String message) {
        return new IllegalArgumentException(where + "：" + message);
    }

    private static String sha256(String text) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
