package com.procheck.engine;

import com.procheck.engine.Review.Detector;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.procheck.engine.Review.Output;
import com.procheck.engine.Review.Result;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/** 独立于 Mapper 接口方法绑定，核对已知查询实体的返回映射。 */
final class MapperResultMapping implements Detector {
    private static final Set<String> SCALARS = Set.of("string", "java.lang.string", "char", "character",
            "java.lang.character", "byte", "short", "int", "integer", "long", "float", "double", "boolean",
            "java.lang.byte", "java.lang.short", "java.lang.integer", "java.lang.long",
            "java.lang.float", "java.lang.double", "java.lang.boolean", "decimal", "bigdecimal", "java.math.bigdecimal",
            "biginteger", "java.math.biginteger", "date", "java.util.date", "java.time.localdate",
            "java.time.localdatetime", "java.time.instant");
    private static final Set<String> PRIMITIVE_ALIASES = Set.of("_byte", "_short", "_char", "_character",
            "_int", "_integer", "_long", "_float", "_double", "_boolean");

    @Override public String id() { return "mapper.explicit-return-map"; }

    @Override public Result scan(Input input) {
        var out = new Output();
        for (String path : input.paths()) {
            if (!path.toLowerCase(Locale.ROOT).endsWith(".xml")) {
                continue;
            }
            try {
                var base = inspect(input, input.git().base(), input.previousPath(path));
                var head = inspect(input, input.git().head(), path);
                if (base.unknown) {
                    out.raw.addAll(head.hits);
                    out.mark(path, "NOT_COVERED", "基准有无法确定的返回类型或映射，无法确认新增范围");
                } else {
                    if ((base.triggered || head.triggered) && (!head.unknown || !head.hits.isEmpty())) {
                        out.compare(path, base.hits, head.hits);
                    }
                    if (head.unknown) {
                        out.mark(path, "NOT_COVERED", "部分查询返回类型、别名或显式映射无法确认");
                    }
                }
            } catch (IllegalArgumentException invalid) {
                out.mark(path, "ERROR", invalid.getMessage());
            }
        }
        return out.result();
    }

    private static final class Check {
        final List<Hit> hits = new ArrayList<>();
        boolean triggered;
        boolean unknown;
    }

    private static Check inspect(Input input, String revision, String path) {
        var result = new Check();
        List<?> entities = (List<?>) input.parameters().getOrDefault("entityResultTypes", List.of());
        input.git().read(revision, path).ifPresent(text -> {
            var root = Xml.parse(text);
            boolean mybatis = root.name.equals("mapper");
            if (!mybatis && !root.name.equals("sqlMap")) {
                return;
            }
            String namespace = root.attributes.getOrDefault("namespace", "");
            String attribute = mybatis ? "resultType" : "resultClass";
            for (var query : root.children("select")) {
                result.triggered = true;
                String id = query.attributes.get("id");
                if (id == null || id.isBlank() || dynamic(id)) {
                    result.unknown = true;
                    continue;
                }
                String map = query.attributes.get("resultMap");
                String declared = query.attributes.get(attribute);
                if (map != null && !map.isBlank()) {
                    result.unknown |= dynamic(map) || declared != null || !localMap(root, namespace, map);
                } else if (declared == null || dynamic(declared) || declared.isBlank()) {
                    result.unknown = true;
                } else if (entities.contains(declared)) {
                    int line = query.attributeLine(attribute);
                    String symbol = namespace + "#" + id;
                    result.hits.add(new Hit("explicit-return-map:" + symbol,
                            "实体查询缺少显式结果映射", "查询以 " + attribute + " 返回已登记的实体 " + declared + "。",
                            "定义 resultMap，登记查询投影与实体属性的对应关系。",
                            Review.evidence(revision, path, text, line, line, symbol)));
                } else if (!SCALARS.contains(declared.toLowerCase(Locale.ROOT))
                        && !PRIMITIVE_ALIASES.contains(declared.toLowerCase(Locale.ROOT))) {
                    result.unknown = true;
                }
            }
        });
        return result;
    }

    private static boolean dynamic(String value) {
        return value.contains("${") || value.contains("#{") || value.startsWith("$") && value.endsWith("$");
    }

    private static boolean localMap(Xml.Node root, String namespace, String map) {
        String local = !namespace.isBlank() && map.startsWith(namespace + ".") ? map.substring(namespace.length() + 1) : map;
        var definitions = root.children("resultMap").stream().filter(node -> local.equals(node.attributes.get("id"))).toList();
        return definitions.size() == 1 && !definitions.get(0).attributes.containsKey("extends")
                && definitions.get(0).children.stream().anyMatch(node ->
                Set.of("id", "result", "constructor", "collection", "association", "discriminator").contains(node.name));
    }
}
