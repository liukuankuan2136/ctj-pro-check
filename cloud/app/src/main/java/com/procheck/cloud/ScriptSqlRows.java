package com.procheck.cloud;

import com.procheck.engine.Review;
import java.util.*;

/**
 * 从初始化脚本中提取简单的单行 INSERT 语句。
 *
 * <p>只服务于脚本依赖的字段级差异：不执行 SQL，不解析函数、子查询或多行 VALUES。
 * 解析失败的行会被忽略，整份脚本仍然可以按哈希被发现；后续需要更完整的 SQL 解析时，
 * 可以替换这个类而不改脚本监控的状态模型。</p>
 */
final class ScriptSqlRows {
    private static final java.util.regex.Pattern INSERT = java.util.regex.Pattern.compile(
            "(?is)^\\s*insert\\s+into\\s+([^\\s(]+)\\s*\\(([^)]*)\\)\\s*values\\s*\\((.*)\\)\\s*;?\\s*$");

    private ScriptSqlRows() { }

    static Map<String, List<Map<String, String>>> parse(String text, Set<String> tables) {
        var wanted = new HashSet<String>();
        for (String table : tables) wanted.add(normalizeTable(table));
        var result = new LinkedHashMap<String, List<Map<String, String>>>();
        for (String statement : statements(withoutLineComments(Review.normalize(text)))) {
            var matcher = INSERT.matcher(statement);
            if (!matcher.matches()) continue;
            String table = normalizeTable(matcher.group(1));
            if (!wanted.contains(table)) continue;
            List<String> columns = split(matcher.group(2));
            List<String> values = split(matcher.group(3));
            if (columns.size() != values.size()) continue;
            var row = new LinkedHashMap<String, String>();
            for (int i = 0; i < columns.size(); i++) {
                row.put(identifier(columns.get(i)), unquote(values.get(i)));
            }
            result.computeIfAbsent(table, ignored -> new ArrayList<>()).add(Collections.unmodifiableMap(row));
        }
        var frozen = new LinkedHashMap<String, List<Map<String, String>>>();
        result.forEach((table, rows) -> frozen.put(table, List.copyOf(rows)));
        return Collections.unmodifiableMap(frozen);
    }

    private static String withoutLineComments(String text) {
        var result = new StringBuilder(text.length());
        boolean quoted = false;
        char quote = 0;
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            if (quoted) {
                result.append(c);
                if (c == quote) {
                    if (i + 1 < text.length() && text.charAt(i + 1) == quote) {
                        result.append(text.charAt(++i));
                    } else {
                        quoted = false;
                    }
                }
            } else if (c == '\'' || c == '"') {
                quoted = true;
                quote = c;
                result.append(c);
            } else if (c == '-' && i + 1 < text.length() && text.charAt(i + 1) == '-') {
                while (i < text.length() && text.charAt(i) != '\n') i++;
                result.append('\n');
            } else {
                result.append(c);
            }
        }
        return result.toString();
    }

    private static List<String> statements(String text) {
        var result = new ArrayList<String>();
        var current = new StringBuilder();
        boolean quoted = false;
        char quote = 0;
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            current.append(c);
            if (quoted) {
                if (c == quote) {
                    if (i + 1 < text.length() && text.charAt(i + 1) == quote) {
                        current.append(text.charAt(++i));
                    } else {
                        quoted = false;
                    }
                }
            } else if (c == '\'' || c == '"') {
                quoted = true;
                quote = c;
            } else if (c == ';') {
                result.add(current.toString());
                current.setLength(0);
            }
        }
        if (!current.toString().isBlank()) result.add(current.toString());
        return result;
    }

    private static List<String> split(String text) {
        var result = new ArrayList<String>();
        var value = new StringBuilder();
        boolean quoted = false;
        char quote = 0;
        int depth = 0;
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            if (quoted) {
                value.append(c);
                if (c == quote) {
                    if (i + 1 < text.length() && text.charAt(i + 1) == quote) {
                        value.append(text.charAt(++i));
                    } else {
                        quoted = false;
                    }
                }
            } else if (c == '\'' || c == '"') {
                quoted = true;
                quote = c;
                value.append(c);
            } else if (c == '(') {
                depth++;
                value.append(c);
            } else if (c == ')') {
                depth--;
                value.append(c);
            } else if (c == ',' && depth == 0) {
                result.add(value.toString().strip());
                value.setLength(0);
            } else {
                value.append(c);
            }
        }
        result.add(value.toString().strip());
        return result;
    }

    private static String normalizeTable(String raw) {
        String value = raw.strip().replace("\"", "");
        int dot = value.lastIndexOf('.');
        return (dot >= 0 ? value.substring(dot + 1) : value).toUpperCase(Locale.ROOT);
    }

    private static String identifier(String raw) {
        return raw.strip().replace("\"", "").toUpperCase(Locale.ROOT);
    }

    private static String unquote(String raw) {
        String value = raw.strip();
        if (value.regionMatches(true, 0, "N'", 0, 2)) value = value.substring(1);
        if (value.length() >= 2) {
            char first = value.charAt(0);
            if ((first == '\'' || first == '"') && value.charAt(value.length() - 1) == first) {
                String inner = value.substring(1, value.length() - 1);
                return first == '\'' ? inner.replace("''", "'") : inner.replace("\"\"", "\"");
            }
        }
        return value.equalsIgnoreCase("null") ? "" : value;
    }
}
