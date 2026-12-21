package com.procheck.cloud;

import java.util.*;
import java.time.Instant;

final class Values {
    private Values() {}
    static Map<String, Object> map(Object... fields) {
        var result = new LinkedHashMap<String, Object>();
        for (int i = 0; i < fields.length; i += 2) result.put((String) fields[i], fields[i + 1]);
        return result;
    }
    static String str(Map<String, ?> data, String key) {
        Object value = data.get(key);
        return value instanceof String s ? s : null;
    }
    static String required(Map<String, ?> data, String key) {
        String result = str(data, key);
        if (result == null || result.isBlank()) throw Problem.bad("缺少或无效的 " + key);
        return result;
    }
    static long number(Map<String, ?> data, String key) {
        if (data.get(key) instanceof Number n && !(n instanceof Double) && !(n instanceof Float)) return n.longValue();
        throw Problem.bad("缺少或无效的 " + key);
    }
    @SuppressWarnings("unchecked")
    static Map<String, Object> object(Object data) {
        if (data instanceof Map<?, ?> value) return (Map<String, Object>) value;
        throw Problem.bad("需要 JSON 对象");
    }
    static List<Map<String, Object>> objects(Object data) {
        if (data instanceof List<?> list) return list.stream().map(Values::object).toList();
        throw Problem.bad("需要 JSON 对象列表");
    }
    static String now() { return Instant.now().toString(); }
    static String id(String kind) { return kind + "-" + UUID.randomUUID(); }
}
