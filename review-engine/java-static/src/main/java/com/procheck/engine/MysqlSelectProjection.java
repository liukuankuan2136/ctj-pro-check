package com.procheck.engine;

import com.procheck.engine.MysqlSqlFile.Token;
import com.procheck.engine.Review.Detector;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.procheck.engine.Review.Output;
import com.procheck.engine.Review.Result;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/** 从固定 SQL 文本和 XML 查询节点定位通配投影。 */
final class MysqlSelectProjection implements Detector {
    private static final Set<String> MODIFIERS = Set.of("ALL", "DISTINCT", "DISTINCTROW", "HIGH_PRIORITY",
            "STRAIGHT_JOIN", "SQL_SMALL_RESULT", "SQL_BIG_RESULT", "SQL_BUFFER_RESULT", "SQL_CACHE",
            "SQL_NO_CACHE", "SQL_CALC_FOUND_ROWS");
    private static final Set<String> ENDS = Set.of("FROM", "INTO", "WHERE", "GROUP", "HAVING", "ORDER", "WINDOW",
            "LIMIT", "FOR", "LOCK", "UNION", "EXCEPT", "INTERSECT");

    @Override public String id() { return "mysql.select-wildcard"; }

    @Override public Result scan(Input input) {
        var out = new Output();
        for (String path : input.paths()) {
            String extension = path.toLowerCase(Locale.ROOT);
            boolean xml = extension.endsWith(".xml");
            if (!xml && !extension.endsWith(".sql")) {
                continue;
            }
            try {
                String previous = input.previousPath(path);
                var base = revision(input, input.git().base(), previous, previous.toLowerCase(Locale.ROOT).endsWith(".xml"));
                var head = revision(input, input.git().head(), path, xml);
                if (base.incomplete) {
                    out.raw.addAll(head.hits);
                    out.mark(path, "NOT_COVERED", "基准查询依赖动态片段或无法静态识别，无法确认新增通配投影");
                } else {
                    if (base.triggered || head.triggered) {
                        if (!head.incomplete || !head.hits.isEmpty()) {
                            out.compare(path, base.hits, head.hits);
                        }
                    }
                    if (head.incomplete) {
                        out.mark(path, "NOT_COVERED", "查询含动态片段或无法静态识别的投影");
                    }
                }
            } catch (IllegalArgumentException problem) {
                out.mark(path, "ERROR", problem.getMessage());
            }
        }
        return out.result();
    }

    private static final class Analysis {
        final List<Hit> hits = new ArrayList<>();
        boolean triggered;
        boolean incomplete;
    }

    private record Source(String revision, String path, String text, String identity, int offset, boolean mapper) {}

    private static Analysis revision(Input input, String revision, String path, boolean xml) {
        var result = new Analysis();
        input.git().read(revision, path).ifPresent(text -> {
            if (!xml) {
                analyze(text, new Source(revision, path, text, "", 0, false), result);
                return;
            }
            var root = Xml.parse(text);
            if (!Set.of("mapper", "sqlMap").contains(root.name)) {
                return;
            }
            var namespace = root.attributes.getOrDefault("namespace", "");
            for (var select : root.children("select")) {
                result.triggered = true;
                if (!select.children.isEmpty()) {
                    result.incomplete = true;
                    continue;
                }
                String id = select.attributes.getOrDefault("id", "");
                String statement = select.text.toString();
                long lastTextLine = select.bodyLine + statement.chars().filter(character -> character == '\n').count();
                boolean unhandledIbatisParameter = root.name.equals("sqlMap")
                        && (statement.contains("$") || statement.contains("#"));
                if (id.isBlank() || id.contains("${") || statement.contains("${")
                        || unhandledIbatisParameter || lastTextLine != select.end) {
                    result.incomplete = true;
                    continue;
                }
                if (!analyze(statement, new Source(revision, path, text, namespace + "#" + id,
                        select.bodyLine - 1, root.name.equals("mapper")), result)) {
                    result.incomplete = true;
                }
            }
        });
        return result;
    }

    private static boolean analyze(String sql, Source source, Analysis out) {
        var file = MysqlSqlFile.read(sql, source.mapper);
        out.incomplete |= file.incomplete();
        boolean selectFound = false;
        for (var tokens : file.statements()) {
            for (int position = 0; position < tokens.size(); position++) {
                if (tokens.get(position).keyword("SELECT")) {
                    selectFound = true;
                    projection(tokens, position + 1, source, out);
                }
            }
        }
        out.triggered |= selectFound;
        return selectFound;
    }

    private static void projection(List<Token> tokens, int afterSelect, Source source, Analysis out) {
        int start = afterSelect;
        while (start < tokens.size() && keyword(tokens.get(start), MODIFIERS)) {
            start++;
        }
        int depth = 0;
        int itemStart = start;
        for (int index = start; index < tokens.size(); index++) {
            var token = tokens.get(index);
            if (depth == 0 && (token.symbol(")") || keyword(token, ENDS))) {
                wildcard(tokens.subList(itemStart, index), source, out);
                return;
            }
            if (depth == 0 && token.symbol(",")) {
                wildcard(tokens.subList(itemStart, index), source, out);
                itemStart = index + 1;
            } else if (token.symbol("(")) {
                depth++;
            } else if (token.symbol(")")) {
                depth--;
            }
        }
        if (depth == 0) {
            wildcard(tokens.subList(itemStart, tokens.size()), source, out);
        } else {
            out.incomplete = true;
        }
    }

    private static boolean keyword(Token token, Set<String> words) {
        return token.kind() == MysqlSqlFile.Kind.WORD && words.contains(token.spelling().toUpperCase(Locale.ROOT));
    }

    private static void wildcard(List<Token> item, Source source, Analysis out) {
        if (item.isEmpty()) {
            out.incomplete = true;
            return;
        }
        if (!item.get(item.size() - 1).symbol("*") || item.size() % 2 == 0) {
            return;
        }
        var qualifier = new ArrayList<String>();
        for (int index = 0; index < item.size() - 1; index += 2) {
            if (!item.get(index).identifier() || !item.get(index + 1).symbol(".")) {
                return;
            }
            qualifier.add(item.get(index).spelling());
        }
        String projection = qualifier.isEmpty() ? "*" : String.join(".", qualifier) + ".*";
        int line = item.get(item.size() - 1).line() + source.offset;
        out.hits.add(new Hit("select-wildcard:" + source.identity + ":" + projection, "SELECT 使用通配列投影",
                "结果列包含 " + projection + "，调用方无法独立声明所需的列。",
                "明确列出当前查询需要的字段，并核对结果映射。",
                Review.evidence(source.revision, source.path, source.text, line, line, source.identity)));
    }
}
