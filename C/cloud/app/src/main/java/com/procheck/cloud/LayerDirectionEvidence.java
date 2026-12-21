package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.objects;

/** 用架构清单和已定位调用链核对直接依赖方向。 */
final class LayerDirectionEvidence {
    private LayerDirectionEvidence() {}

    private record Direction(String from, String to) {}
    private record Call(String from, String to, String sourcePath, String callSite) {}
    private record Namespace(String prefix, String layer) {}

    static Verdict evaluate(Map<String, Object> material) {
        text(material, "architectureRef");
        text(material, "reviewRef");
        boolean hasArchitecture = flag(material, "architectureComplete");
        var layers = new HashSet<String>();
        var prefixes = new HashMap<String, String>();
        for (var row : objects(material.get("layers"))) {
            String id = text(row, "layerId");
            if (!layers.add(id)) {
                throw Problem.bad("架构清单的应用层重复：" + id);
            }
            for (String prefix : names(row, "namespaces")) {
                if (!prefix.matches("[\\p{javaJavaIdentifierStart}][\\p{javaJavaIdentifierPart}]*"
                        + "(\\.[\\p{javaJavaIdentifierStart}][\\p{javaJavaIdentifierPart}]*)*")) {
                    throw Problem.bad("无效的分层命名空间 " + prefix);
                }
                if (prefixes.putIfAbsent(prefix, id) != null) {
                    throw Problem.bad("命名空间被重复登记：" + prefix);
                }
            }
        }
        var namespaces = prefixes.entrySet().stream().map(e -> new Namespace(e.getKey(), e.getValue()))
                .sorted(Comparator.comparingInt((Namespace n) -> n.prefix().length()).reversed()).toList();
        var allowed = new HashMap<Direction, Set<String>>();
        for (var row : objects(material.get("allowedDirections"))) {
            var edge = new Direction(text(row, "fromLayer"), text(row, "toLayer"));
            if (!layers.contains(edge.from()) || !layers.contains(edge.to())) {
                throw Problem.bad("允许方向包含未登记的应用层");
            }
            Set<String> entries = row.containsKey("entrySymbols") ? Set.copyOf(names(row, "entrySymbols")) : Set.of();
            if (allowed.putIfAbsent(edge, entries) != null) {
                throw Problem.bad("允许方向重复登记");
            }
            if (entries.stream().anyMatch(entry -> !edge.to().equals(layerOf(entry, namespaces)))) {
                throw Problem.bad("指定入口不属于被依赖的应用层");
            }
        }
        var exceptions = new HashSet<Call>();
        for (var row : objects(material.get("approvedExceptions"))) {
            text(row, "approvalRef");
            text(row, "reason");
            if (!exceptions.add(call(row))) {
                throw Problem.bad("同一调用的例外重复登记");
            }
        }
        if (!hasArchitecture || namespaces.isEmpty()) {
            return new Verdict("NOT_COVERED", "未提供完整分层、命名空间和允许方向清单");
        }
        boolean complete = flag(material, "tracesComplete");
        int calls = 0;
        var violations = new ArrayList<String>();
        for (var trace : objects(material.get("traces"))) {
            String reference = text(trace, "traceRef");
            var links = objects(trace.get("calls")).stream().map(LayerDirectionEvidence::call).toList();
            if (links.isEmpty()) {
                complete = false;
                continue;
            }
            for (int index = 0; index < links.size(); index++) {
                var link = links.get(index);
                if (index > 0 && !links.get(index - 1).to().equals(link.from())) {
                    throw Problem.bad("调用链的相邻起止符号不连续：" + reference);
                }
                String from = layerOf(link.from(), namespaces);
                String to = layerOf(link.to(), namespaces);
                if (from == null || to == null) {
                    complete = false;
                    continue;
                }
                calls++;
                var entries = allowed.get(new Direction(from, to));
                boolean permitted = entries != null && (entries.isEmpty() || entries.contains(link.to()));
                if (!permitted && !exceptions.contains(link)) {
                    violations.add(link.sourcePath() + " " + link.callSite() + " " + link.from() + " → " + link.to()
                            + "（" + from + " → " + to + "，" + reference + "）");
                }
            }
        }
        if (!violations.isEmpty()) {
            return new Verdict("HIT", "调用方向或直接入口超出架构约定："
                    + String.join("；", violations.stream().distinct().limit(5).toList())
                    + (complete ? "" : "。其余链路仍有覆盖缺口"));
        }
        return complete && calls > 0 ? new Verdict("PASS", "当前范围的调用方向和跨层入口均符合架构清单")
                : new Verdict("NOT_COVERED", "缺少可归属的完整调用链或部分符号无法定位到应用层");
    }

    private static Call call(Map<String, Object> row) {
        String path = text(row, "sourcePath");
        if (!Rules.relativePath(path)) {
            throw Problem.bad("调用位置需要仓库相对路径");
        }
        return new Call(symbol(row, "fromSymbol"), symbol(row, "toSymbol"), path, text(row, "callSite"));
    }

    private static String symbol(Map<String, Object> row, String field) {
        String value = text(row, field);
        if (!value.matches("[^#\\s]+#[^#\\s]+")) {
            throw Problem.bad("调用目标需要带所属类型和方法的符号 " + field);
        }
        return value;
    }

    private static String layerOf(String symbol, List<Namespace> namespaces) {
        int position = symbol.indexOf('#');
        if (position < 0) {
            return null;
        }
        String type = symbol.substring(0, position);
        return namespaces.stream().filter(n -> type.startsWith(n.prefix() + "."))
                .map(Namespace::layer).findFirst().orElse(null);
    }

    private static List<String> names(Map<String, Object> row, String field) {
        if (!(row.get(field) instanceof List<?> values) || values.isEmpty()
                || !values.stream().allMatch(v -> v instanceof String s && !s.isBlank() && s.equals(s.strip()))
                || new HashSet<>(values).size() != values.size()) {
            throw Problem.bad("架构清单需要明确且无重复的 " + field);
        }
        return values.stream().map(String.class::cast).toList();
    }
}
