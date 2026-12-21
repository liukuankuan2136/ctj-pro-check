package com.procheck.engine;

import com.procheck.engine.MysqlSqlFile.Token;
import com.procheck.engine.Review.Detector;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.procheck.engine.Review.Output;
import com.procheck.engine.Review.Result;

import java.math.BigInteger;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Pattern;

final class MysqlDdlRules {
    private MysqlDdlRules() {}

    static final class Evaluation {
        final List<Hit> hits = new ArrayList<>();
        boolean triggered;
        boolean unknown;
        String unknownReason;
    }

    abstract static class DdlDetector implements Detector {
        abstract void check(Input input, String revision, String path, String text, MysqlDdl model, Evaluation out);

        @Override public final Result scan(Input input) {
            var out = new Output();
            for (String path : input.paths()) {
                if (!path.toLowerCase(Locale.ROOT).endsWith(".sql")) {
                    continue;
                }
                try {
                    var base = revision(input, input.git().base(), input.previousPath(path));
                    var head = revision(input, input.git().head(), path);
                    if (base.unknown) {
                        out.raw.addAll(head.hits);
                        out.mark(path, "NOT_COVERED", Objects.requireNonNullElse(base.unknownReason,
                                "基准的 MySQL 声明不完整，无法确认新增范围"));
                    } else if (head.unknown) {
                        if (!head.hits.isEmpty()) {
                            out.compare(path, base.hits, head.hits);
                        }
                        out.mark(path, "NOT_COVERED", Objects.requireNonNullElse(head.unknownReason,
                                "部分 MySQL DDL 或命名依据无法由静态文本确认"));
                    } else if (base.triggered || head.triggered) {
                        out.compare(path, base.hits, head.hits);
                    } else {
                        out.mark(path, "NOT_TRIGGERED", "变更中没有适用的 MySQL DDL 声明");
                    }
                } catch (IllegalArgumentException e) {
                    out.mark(path, "ERROR", e.getMessage());
                }
            }
            return out.result();
        }

        private Evaluation revision(Input input, String revision, String path) {
            var result = new Evaluation();
            input.git().read(revision, path).ifPresent(source -> {
                var model = MysqlDdl.read(source);
                result.unknown = model.incomplete;
                result.triggered = model.triggered;
                check(input, revision, path, source, model, result);
            });
            return result;
        }
    }

    static final class IdentifierShape extends DdlDetector {
        private static final Pattern SHAPE = Pattern.compile("[a-z_][a-z0-9_]*");
        private static final Pattern NUMERIC_SEGMENT = Pattern.compile("_[0-9]+_");

        @Override public String id() { return "mysql.ddl-identifier-shape"; }

        @Override void check(Input input, String revision, String path, String text, MysqlDdl model, Evaluation out) {
            for (var name : model.names) {
                var token = name.token();
                String spelling = token.spelling();
                if (!SHAPE.matcher(spelling).matches() || NUMERIC_SEGMENT.matcher(spelling).find()) {
                    String label = switch (name.role()) {
                        case SCHEMA -> "库名";
                        case TABLE -> "表名";
                        case COLUMN -> "列名";
                    };
                    String identity = name.role() + ":" + name.owner() + ":" + spelling;
                    out.hits.add(hit("ddl-name:" + identity, label + "字符不符合约定",
                            label + " " + spelling + " 应使用小写字母、数字和下划线，且数字不能开头或独立夹在下划线之间。",
                            "调整物理标识符，复核迁移脚本及应用引用。",
                            revision, path, text, token.line(), identity));
                }
            }
        }
    }

    static final class ReservedNames extends DdlDetector {
        @Override public String id() { return "mysql.ddl-reserved-names"; }

        @Override void check(Input input, String revision, String path, String text, MysqlDdl model, Evaluation out) {
            if (!model.triggered) {
                return;
            }
            var version = (String) input.parameters().get("mysqlKeywordVersion");
            var reference = (String) input.parameters().get("mysqlKeywordSource");
            List<?> words = (List<?>) input.parameters().getOrDefault("mysqlReservedWords", List.of());
            if (version == null || !version.matches("[0-9]+\\.[0-9]+(\\.[0-9]+)?")
                    || reference == null || words.isEmpty()) {
                out.unknown = true;
                out.unknownReason = "需要绑定目标 MySQL 版本、保留字清单及来源";
                return;
            }
            var keywords = new HashSet<String>();
            words.forEach(word -> keywords.add(word.toString().toUpperCase(Locale.ROOT)));
            for (var name : model.names) {
                examine(name.role().name(), name.owner(), name.token(), keywords, version, reference,
                        revision, path, text, out);
            }
            for (var index : model.indexes) {
                if (index.name() != null && (index.kind() != MysqlDdl.IndexKind.PRIMARY
                        || !index.name().spelling().equalsIgnoreCase("PRIMARY"))) {
                    examine("INDEX", index.table(), index.name(), keywords, version, reference,
                            revision, path, text, out);
                }
            }
        }

        private static void examine(String role, String owner, Token token, Set<String> keywords,
                                    String version, String reference, String revision, String path,
                                    String text, Evaluation out) {
            String word = token.spelling().toUpperCase(Locale.ROOT);
            if (!keywords.contains(word)) {
                return;
            }
            String identity = role + ":" + owner + ":" + word;
            var location = Review.evidence(revision, path, text, token.line(), token.line(), identity);
            out.hits.add(new Hit("ddl-reserved-name:" + identity, "MySQL 标识符使用保留字",
                    "目标 MySQL " + version + " 的关键字清单将 " + token.spelling() + " 列为保留字。",
                    "改用含义明确的物理标识符，同时更新迁移及调用方。", List.of(location), List.of(location),
                    null, null, Map.of("mysqlVersion", version, "keywordSource", reference, "reservedWord", word)));
        }
    }

    static final class IndexNaming extends DdlDetector {
        @Override public String id() { return "mysql.ddl-index-naming"; }

        @Override void check(Input input, String revision, String path, String text, MysqlDdl model, Evaluation out) {
            boolean orderedFields = "FIELDS_IN_ORDER".equals(input.parameters().get("compositeIndexNaming"));
            for (var index : model.indexes) {
                if (index.kind() == MysqlDdl.IndexKind.PRIMARY && index.name() == null) {
                    continue; // MySQL 原生主键元数据名称是 PRIMARY。
                }
                if (index.name() == null) {
                    out.unknown = true;
                    continue;
                }
                String name = index.name().spelling();
                String prefix = switch (index.kind()) {
                    case PRIMARY -> "pk_";
                    case UNIQUE -> "uk_";
                    case ORDINARY -> "idx_";
                };
                var fields = index.terms().stream().map(IndexNaming::simpleField).toList();
                boolean nameReadable = !fields.isEmpty() && fields.stream().noneMatch(Objects::isNull);
                if (index.kind() == MysqlDdl.IndexKind.PRIMARY && name.equalsIgnoreCase("PRIMARY")) {
                    continue;
                }
                if (!name.startsWith(prefix)) {
                    report(index, "名称应以 " + prefix + " 开头。", revision, path, text, out);
                } else if (!nameReadable || (fields.size() > 1 && !orderedFields)) {
                    out.unknown = true;
                } else {
                    String expected = prefix + String.join("_", fields);
                    if (!name.equals(expected)) {
                        report(index, "按声明中的字段顺序，名称应为 " + expected + "。", revision, path, text, out);
                    }
                }
            }
        }

        private static String simpleField(List<Token> part) {
            if (part.isEmpty() || !part.get(0).identifier()) {
                return null;
            }
            int position = 1;
            if (MysqlDdl.atSymbol(part, 1, "(") && part.size() >= 4
                    && part.get(2).spelling().matches("[0-9]+") && MysqlDdl.atSymbol(part, 3, ")")) {
                position = 4;
            }
            if (MysqlDdl.has(part, position, "ASC", "DESC")) {
                position++;
            }
            return position == part.size() ? part.get(0).spelling() : null;
        }

        private static void report(MysqlDdl.Index index, String detail, String revision, String path, String text,
                                   Evaluation out) {
            String symbol = index.table() + "." + index.name().spelling();
            out.hits.add(hit("ddl-index:" + index.kind() + ":" + symbol, "MySQL 索引名称不符合约定",
                    detail, "按索引类型及字段顺序调整名称，并复核迁移影响。",
                    revision, path, text, index.name().line(), symbol));
        }
    }

    static final class ForeignKeys extends DdlDetector {
        @Override public String id() { return "mysql.ddl-foreign-key"; }

        @Override void check(Input input, String revision, String path, String text, MysqlDdl model, Evaluation out) {
            List<?> external = (List<?>) input.parameters().getOrDefault("externalSchemaTables", List.of());
            out.unknown |= model.foreignKeysIncomplete;
            for (var foreign : model.foreignKeys) {
                if (external.contains(foreign.table())) {
                    continue;
                }
                String identity = foreign.table() + "(" + String.join(",", foreign.columns()) + ") → "
                        + foreign.referencedTable() + "(" + String.join(",", foreign.referencedColumns()) + ")";
                String actions = foreign.actions().isEmpty() ? "使用默认约束行为" : String.join("、", foreign.actions());
                var location = Review.evidence(revision, path, text, foreign.declaration().line(),
                        foreign.declaration().line(), identity);
                out.hits.add(new Hit("ddl-foreign-key:" + identity + ":" + actions,
                        "业务表定义了外键", identity + "，" + actions + "。",
                        "核对应用层关联维护方案。外部模式使用确切表名登记并保留评审依据。",
                        List.of(location), List.of(location), null, null,
                        Map.of("table", foreign.table(), "columns", foreign.columns(), "referencedTable",
                                foreign.referencedTable(), "referencedColumns", foreign.referencedColumns(),
                                "actions", foreign.actions())));
            }
        }
    }

    static final class VarcharLength extends DdlDetector {
        private static final BigInteger MAX_CHARACTERS = BigInteger.valueOf(5000);

        @Override public String id() { return "mysql.ddl-varchar-length"; }

        @Override void check(Input input, String revision, String path, String text, MysqlDdl model, Evaluation out) {
            for (var column : model.columns) {
                var definition = column.definition();
                if (!MysqlDdl.has(definition, 0, "VARCHAR")) {
                    continue;
                }
                if (!MysqlDdl.atSymbol(definition, 1, "(") || !MysqlDdl.atSymbol(definition, 3, ")")
                        || !definition.get(2).spelling().matches("[0-9]+")) {
                    out.unknown = true;
                    continue;
                }
                String literal = definition.get(2).spelling();
                if (literal.length() > 20) {
                    out.unknown = true;
                    continue;
                }
                var length = new BigInteger(literal);
                if (length.compareTo(MAX_CHARACTERS) > 0) {
                    String symbol = column.table() + "." + column.name().spelling();
                    out.hits.add(hit("ddl-varchar:" + symbol, "VARCHAR 声明长度超过 5000 字符",
                            "声明长度为 " + length + " 个字符。",
                            "根据长度分布、读写与索引要求，评估 TEXT 或按主键关联拆分。",
                            revision, path, text, column.name().line(), symbol));
                }
            }
        }
    }

    private static Hit hit(String key, String title, String reason, String guidance, String revision, String path,
                           String text, int line, String symbol) {
        return new Hit(key, title, reason, guidance, Review.evidence(revision, path, text, line, line, symbol));
    }
}
