package com.procheck.engine;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/** 只读取固定提交的 MySQL 文本，保留声明位置和未解析的语法范围。 */
final class MysqlSqlFile {
    enum Kind { WORD, IDENTIFIER, STRING, SYMBOL }

    record Token(String spelling, Kind kind, int line) {
        boolean keyword(String value) {
            return kind == Kind.WORD && value.equals(spelling.toUpperCase(Locale.ROOT));
        }

        boolean symbol(String value) {
            return kind == Kind.SYMBOL && value.equals(spelling);
        }

        boolean identifier() {
            return kind == Kind.WORD || kind == Kind.IDENTIFIER;
        }
    }

    record File(List<List<Token>> statements, boolean incomplete) {}

    private MysqlSqlFile() {}

    static File read(String raw) {
        return read(raw, false);
    }

    static File read(String raw, boolean mapperParameters) {
        String source = Review.normalize(raw);
        var statements = new ArrayList<List<Token>>();
        var current = new ArrayList<Token>();
        boolean incomplete = false;
        int line = 1;
        for (int position = 0; position < source.length();) {
            char character = source.charAt(position);
            if (Character.isWhitespace(character)) {
                line += character == '\n' ? 1 : 0;
                position++;
                continue;
            }
            if (mapperParameters && source.startsWith("#{", position)) {
                int closing = source.indexOf('}', position + 2);
                if (closing < 0 || source.substring(position + 2, closing).isBlank()
                        || source.substring(position + 2, closing).indexOf('{') >= 0) {
                    return new File(List.copyOf(statements), true);
                }
                current.add(new Token("?", Kind.SYMBOL, line));
                line += countLines(source, position, closing + 1);
                position = closing + 1;
                continue;
            }
            incomplete |= source.startsWith("${", position) || source.startsWith("#{", position)
                    || source.startsWith("{{", position);
            if (character == '#' || lineComment(source, position)) {
                int next = source.indexOf('\n', position);
                position = next < 0 ? source.length() : next;
                continue;
            }
            if (source.startsWith("/*", position)) {
                int closing = source.indexOf("*/", position + 2);
                if (closing < 0) {
                    incomplete = true;
                    break;
                }
                incomplete |= source.startsWith("/*!", position);
                int end = closing + 2;
                line += countLines(source, position, end);
                position = end;
                continue;
            }
            if (character == '\'' || character == '"' || character == '`') {
                Quoted quoted = quoted(source, position, character);
                if (quoted == null) {
                    incomplete = true;
                    break;
                }
                Kind kind = character == '`' ? Kind.IDENTIFIER : Kind.STRING;
                current.add(new Token(quoted.spelling(), kind, line));
                line += countLines(source, position, quoted.end());
                position = quoted.end();
            } else if (identifierCharacter(character)) {
                int end = position + 1;
                while (end < source.length() && identifierCharacter(source.charAt(end))) {
                    end++;
                }
                var word = new Token(source.substring(position, end), Kind.WORD, line);
                if (current.isEmpty() && word.keyword("DELIMITER")) {
                    return new File(List.copyOf(statements), true);
                }
                current.add(word);
                position = end;
            } else if (character == ';') {
                if (!current.isEmpty()) {
                    statements.add(List.copyOf(current));
                    current.clear();
                }
                position++;
            } else {
                current.add(new Token(String.valueOf(character), Kind.SYMBOL, line));
                position++;
            }
        }
        if (!current.isEmpty()) {
            statements.add(List.copyOf(current));
        }
        return new File(List.copyOf(statements), incomplete);
    }

    private static boolean identifierCharacter(char character) {
        return character == '_' || character == '$' || Character.isLetterOrDigit(character) || character >= '\u0080';
    }

    private static boolean lineComment(String source, int start) {
        int after = start + 2;
        return source.startsWith("--", start) && (after == source.length() || Character.isWhitespace(source.charAt(after)));
    }

    private static int countLines(String source, int start, int end) {
        int count = 0;
        for (int index = start; index < end; index++) {
            if (source.charAt(index) == '\n') {
                count++;
            }
        }
        return count;
    }

    private record Quoted(String spelling, int end) {}

    private static Quoted quoted(String source, int start, char quote) {
        var spelling = new StringBuilder();
        int position = start + 1;
        while (position < source.length()) {
            char character = source.charAt(position++);
            if (character == quote) {
                if (position == source.length() || source.charAt(position) != quote) {
                    return new Quoted(spelling.toString(), position);
                }
                position++;
            } else if (character == '\\' && quote != '`' && position < source.length()) {
                character = source.charAt(position++);
            }
            spelling.append(character);
        }
        return null;
    }
}
