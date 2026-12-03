package com.procheck.engine;

import com.procheck.engine.MysqlSqlFile.Token;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/** 提取静态 MySQL 表声明、字段及索引，未读取的 DDL 单独保留覆盖缺口。 */
final class MysqlDdl {
    enum Role { SCHEMA, TABLE, COLUMN }
    enum IndexKind { PRIMARY, UNIQUE, ORDINARY }

    record Name(Role role, String owner, Token token) {}
    record Column(String table, Token name, List<Token> definition) {}
    record Index(String table, IndexKind kind, Token name, List<List<Token>> terms, int line) {}
    record ForeignKey(String table, List<String> columns, String referencedTable,
                      List<String> referencedColumns, List<String> actions, Token declaration) {}

    private record Qualified(String schema, Token name, int end) {
        String identity() { return schema.isEmpty() ? name.spelling() : schema + "." + name.spelling(); }
    }

    final List<Name> names = new ArrayList<>();
    final List<Column> columns = new ArrayList<>();
    final List<Index> indexes = new ArrayList<>();
    final List<ForeignKey> foreignKeys = new ArrayList<>();
    boolean incomplete;
    boolean foreignKeysIncomplete;
    boolean triggered;

    private MysqlDdl() {}

    static MysqlDdl read(String content) {
        var file = MysqlSqlFile.read(content);
        var model = new MysqlDdl();
        model.incomplete = file.incomplete();
        for (var statement : file.statements()) {
            model.statement(statement);
        }
        return model;
    }

    private void statement(List<Token> tokens) {
        if (has(tokens, 0, "CREATE")) {
            create(tokens);
        } else if (has(tokens, 0, "ALTER") && has(tokens, 1, "TABLE")) {
            alter(tokens);
        } else if (has(tokens, 0, "RENAME") && has(tokens, 1, "TABLE")) {
            renameTables(tokens);
        } else if (has(tokens, 0, "SET") && tokens.stream().anyMatch(token -> token.keyword("SQL_MODE"))) {
            incomplete = true;
        }
    }

    private void create(List<Token> tokens) {
        int head = has(tokens, 1, "TEMPORARY") ? 2 : 1;
        if (has(tokens, head, "DATABASE", "SCHEMA")) {
            triggered = true;
            Token schema = identifier(tokens, skipIfNotExists(tokens, head + 1));
            if (schema == null) {
                incomplete = true;
            } else {
                names.add(new Name(Role.SCHEMA, "", schema));
            }
        } else if (has(tokens, head, "TABLE")) {
            triggered = true;
            var table = qualified(tokens, skipIfNotExists(tokens, head + 1));
            if (table == null) {
                incomplete = true;
                return;
            }
            names.add(new Name(Role.TABLE, table.schema(), table.name()));
            int close = closingParen(tokens, table.end());
            if (close <= table.end() + 1) {
                incomplete = true;
                return;
            }
            for (var element : split(tokens.subList(table.end() + 1, close))) {
                tableElement(table.identity(), element, 0, true);
            }
        } else if (has(tokens, head, "INDEX") || has(tokens, head, "UNIQUE") && has(tokens, head + 1, "INDEX")) {
            triggered = true;
            boolean unique = has(tokens, head, "UNIQUE");
            int indexHead = unique ? head + 1 : head;
            Token name = identifier(tokens, indexHead + 1);
            int on = indexHead + 2;
            if (has(tokens, on, "USING")) {
                on += 2;
            }
            var table = has(tokens, on, "ON") ? qualified(tokens, on + 1) : null;
            int close = table == null ? -1 : closingParen(tokens, table.end());
            if (name == null || close < 0) {
                incomplete = true;
                return;
            }
            indexes.add(new Index(table.identity(), unique ? IndexKind.UNIQUE : IndexKind.ORDINARY, name,
                    split(tokens.subList(table.end() + 1, close)), name.line()));
        }
    }

    private void alter(List<Token> tokens) {
        triggered = true;
        var table = qualified(tokens, 2);
        if (table == null) {
            incomplete = true;
            return;
        }
        for (var action : split(tokens.subList(table.end(), tokens.size()))) {
            if (has(action, 0, "ADD")) {
                int head = skipWord(action, 1, "COLUMN");
                if (atSymbol(action, head, "(")) {
                    int close = closingParen(action, head);
                    if (close < 0) {
                        incomplete = true;
                    } else {
                        for (var part : split(action.subList(head + 1, close))) {
                            tableElement(table.identity(), part, 0, true);
                        }
                    }
                } else {
                    tableElement(table.identity(), action, head, true);
                }
            } else if (has(action, 0, "CHANGE")) {
                int head = skipWord(action, 1, "COLUMN");
                var previous = identifier(action, head);
                var next = identifier(action, head + 1);
                if (previous == null || next == null) {
                    incomplete = true;
                } else {
                    tableElement(table.identity(), action, head + 1, !previous.spelling().equals(next.spelling()));
                }
            } else if (has(action, 0, "MODIFY")) {
                tableElement(table.identity(), action, skipWord(action, 1, "COLUMN"), false);
            } else if (has(action, 0, "RENAME")) {
                rename(table, action);
            }
        }
    }

    private void renameTables(List<Token> tokens) {
        triggered = true;
        for (var pair : split(tokens.subList(2, tokens.size()))) {
            var from = qualified(pair, 0);
            var to = from != null && has(pair, from.end(), "TO") ? qualified(pair, from.end() + 1) : null;
            addRenamedTable(to);
        }
    }

    private void rename(Qualified table, List<Token> action) {
        if (has(action, 1, "COLUMN")) {
            var target = has(action, 3, "TO") ? identifier(action, 4) : null;
            if (target == null) {
                incomplete = true;
            } else {
                names.add(new Name(Role.COLUMN, table.identity(), target));
            }
        } else if (has(action, 1, "INDEX", "KEY")) {
            incomplete = true;
        } else {
            addRenamedTable(qualified(action, has(action, 1, "TO", "AS") ? 2 : 1));
        }
    }

    private void addRenamedTable(Qualified table) {
        if (table == null) {
            incomplete = true;
        } else {
            names.add(new Name(Role.TABLE, table.schema(), table.name()));
        }
    }

    private void tableElement(String table, List<Token> tokens, int head, boolean declaresName) {
        Token first = identifier(tokens, head);
        if (first == null) {
            incomplete = true;
            return;
        }
        int type = head;
        if (has(tokens, type, "CONSTRAINT")) {
            type++;
            if (identifier(tokens, type) != null && !has(tokens, type, "PRIMARY", "UNIQUE", "FOREIGN", "CHECK")) {
                type++;
            }
        }
        if (has(tokens, type, "FOREIGN")) {
            addForeignKey(table, tokens, type);
            return;
        }
        if (has(tokens, type, "CHECK", "FULLTEXT", "SPATIAL")) {
            return;
        }
        if (has(tokens, type, "PRIMARY", "UNIQUE", "KEY", "INDEX")) {
            addIndex(table, tokens, type);
            return;
        }
        if (type != head || identifier(tokens, head + 1) == null) {
            incomplete = true;
            return;
        }
        if (declaresName) {
            names.add(new Name(Role.COLUMN, table, first));
        }
        columns.add(new Column(table, first, List.copyOf(tokens.subList(head + 1, tokens.size()))));
        if (tokens.subList(head + 1, tokens.size()).stream().anyMatch(token -> token.keyword("REFERENCES"))) {
            foreignKeysIncomplete = true;
        }
    }

    private void addForeignKey(String table, List<Token> tokens, int start) {
        int open = start + 2;
        if (identifier(tokens, open) != null) {
            open++;
        }
        int close = closingParen(tokens, open);
        var target = close >= 0 && has(tokens, close + 1, "REFERENCES") ? qualified(tokens, close + 2) : null;
        int targetClose = target == null ? -1 : closingParen(tokens, target.end());
        if (!has(tokens, start + 1, "KEY") || targetClose < 0) {
            foreignKeysIncomplete = true;
            return;
        }
        var columns = foreignKeyColumns(tokens, open, close);
        var referencedColumns = foreignKeyColumns(tokens, target.end(), targetClose);
        var actions = foreignKeyActions(tokens, targetClose + 1);
        if (columns.isEmpty() || referencedColumns.size() != columns.size() || actions == null) {
            foreignKeysIncomplete = true;
            return;
        }
        foreignKeys.add(new ForeignKey(table, columns, target.identity(), referencedColumns, actions, tokens.get(start)));
    }

    private static List<String> foreignKeyColumns(List<Token> tokens, int open, int close) {
        var parts = split(tokens.subList(open + 1, close));
        if (parts.stream().anyMatch(part -> part.size() != 1 || !part.get(0).identifier())) {
            return List.of();
        }
        return parts.stream().map(part -> part.get(0).spelling()).toList();
    }

    private static List<String> foreignKeyActions(List<Token> tokens, int start) {
        int next = start;
        if (has(tokens, next, "MATCH") && has(tokens, next + 1, "FULL", "PARTIAL", "SIMPLE")) {
            next += 2;
        }
        var actions = new ArrayList<String>();
        while (next < tokens.size()) {
            if (!has(tokens, next, "ON") || !has(tokens, next + 1, "DELETE", "UPDATE")) {
                return null;
            }
            String operation = tokens.get(next + 1).spelling().toUpperCase(Locale.ROOT);
            next += 2;
            int length;
            if (has(tokens, next, "CASCADE", "RESTRICT")) {
                length = 1;
            } else if (has(tokens, next, "SET") && has(tokens, next + 1, "NULL", "DEFAULT")
                    || has(tokens, next, "NO") && has(tokens, next + 1, "ACTION")) {
                length = 2;
            } else {
                return null;
            }
            var action = tokens.subList(next, next + length).stream().map(Token::spelling).toList();
            if (actions.stream().anyMatch(previous -> previous.startsWith(operation + " "))) {
                return null;
            }
            actions.add(operation + " " + String.join(" ", action).toUpperCase(Locale.ROOT));
            next += length;
        }
        return actions.stream().sorted().toList();
    }

    private void addIndex(String table, List<Token> tokens, int start) {
        IndexKind kind = has(tokens, start, "PRIMARY") ? IndexKind.PRIMARY
                : has(tokens, start, "UNIQUE") ? IndexKind.UNIQUE : IndexKind.ORDINARY;
        int head = start + 1;
        if (kind != IndexKind.ORDINARY && has(tokens, head, "KEY", "INDEX")) {
            head++;
        }
        Token name = identifier(tokens, head);
        if (name != null && !name.keyword("USING")) {
            head++;
        } else {
            name = null;
        }
        if (has(tokens, head, "USING")) {
            head += 2;
        }
        int close = closingParen(tokens, head);
        if (close < 0) {
            incomplete = true;
            return;
        }
        indexes.add(new Index(table, kind, name, split(tokens.subList(head + 1, close)), tokens.get(start).line()));
    }

    private static Qualified qualified(List<Token> tokens, int start) {
        var first = identifier(tokens, start);
        if (first == null) {
            return null;
        }
        if (atSymbol(tokens, start + 1, ".")) {
            var second = identifier(tokens, start + 2);
            return second == null ? null : new Qualified(first.spelling(), second, start + 3);
        }
        return new Qualified("", first, start + 1);
    }

    private static int skipIfNotExists(List<Token> tokens, int offset) {
        return has(tokens, offset, "IF") && has(tokens, offset + 1, "NOT") && has(tokens, offset + 2, "EXISTS")
                ? offset + 3 : offset;
    }

    private static int skipWord(List<Token> tokens, int offset, String word) {
        return has(tokens, offset, word) ? offset + 1 : offset;
    }

    private static Token identifier(List<Token> tokens, int position) {
        return position < tokens.size() && tokens.get(position).identifier() ? tokens.get(position) : null;
    }

    static boolean has(List<Token> tokens, int position, String... words) {
        if (position >= tokens.size()) {
            return false;
        }
        for (String word : words) {
            if (tokens.get(position).keyword(word)) {
                return true;
            }
        }
        return false;
    }

    static boolean atSymbol(List<Token> tokens, int position, String symbol) {
        return position < tokens.size() && tokens.get(position).symbol(symbol);
    }

    private static int closingParen(List<Token> tokens, int open) {
        if (!atSymbol(tokens, open, "(")) {
            return -1;
        }
        int depth = 1;
        for (int index = open + 1; index < tokens.size(); index++) {
            if (atSymbol(tokens, index, "(")) {
                depth++;
            } else if (atSymbol(tokens, index, ")") && --depth == 0) {
                return index;
            }
        }
        return -1;
    }

    private static List<List<Token>> split(List<Token> tokens) {
        var parts = new ArrayList<List<Token>>();
        int start = 0;
        int depth = 0;
        for (int index = 0; index < tokens.size(); index++) {
            if (atSymbol(tokens, index, "(")) {
                depth++;
            } else if (atSymbol(tokens, index, ")")) {
                depth--;
            } else if (depth == 0 && atSymbol(tokens, index, ",")) {
                parts.add(List.copyOf(tokens.subList(start, index)));
                start = index + 1;
            }
        }
        if (start < tokens.size()) {
            parts.add(List.copyOf(tokens.subList(start, tokens.size())));
        }
        return parts;
    }
}
