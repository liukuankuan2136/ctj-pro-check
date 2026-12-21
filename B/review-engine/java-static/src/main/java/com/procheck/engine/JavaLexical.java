package com.procheck.engine;

import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;

/** 保留源码中的 token 位置，包括 javac 不作为普通语法节点提供的注释。 */
final class JavaLexical {
    private static final Pattern UNICODE_ESCAPE = Pattern.compile("\\\\u+[0-9a-fA-F]{4}");

    enum Kind { CODE, LINE_COMMENT, BLOCK_COMMENT }

    record Token(int start, int end, Kind kind) {
        boolean isComment() { return kind != Kind.CODE; }
    }

    private final String source;
    final List<Token> tokens;

    private JavaLexical(String source, List<Token> tokens) {
        this.source = source;
        this.tokens = List.copyOf(tokens);
    }

    static JavaLexical scan(String source) {
        // Unicode 转义早于 Java 分词。原始 token 边界不能核对时由规则保留未覆盖。
        if (UNICODE_ESCAPE.matcher(source).find()) {
            return null;
        }
        var tokens = new ArrayList<Token>();
        int start = 0;
        while (start < source.length()) {
            int character = source.codePointAt(start);
            if (Character.isWhitespace(character)) {
                start += Character.charCount(character);
                continue;
            }
            Kind kind = Kind.CODE;
            int end;
            if (source.startsWith("//", start)) {
                kind = Kind.LINE_COMMENT;
                int newline = source.indexOf('\n', start + 2);
                end = newline < 0 ? source.length() : newline;
            } else if (source.startsWith("/*", start)) {
                kind = Kind.BLOCK_COMMENT;
                int closed = source.indexOf("*/", start + 2);
                end = closed < 0 ? source.length() : closed + 2;
            } else if (source.startsWith("\"\"\"", start)) {
                end = quotedEnd(source, start + 3, "\"\"\"");
            } else if (character == '\"' || character == '\'') {
                end = quotedEnd(source, start + 1, String.valueOf((char) character));
            } else {
                end = start + Character.charCount(character);
                if (Character.isJavaIdentifierPart(character)) {
                    while (end < source.length() && Character.isJavaIdentifierPart(source.codePointAt(end))) {
                        end += Character.charCount(source.codePointAt(end));
                    }
                }
            }
            tokens.add(new Token(start, end, kind));
            start = end;
        }
        return new JavaLexical(source, tokens);
    }

    Token firstCodeAtOrAfter(long offset) {
        for (int index = indexAtOrAfter(offset); index < tokens.size(); index++) {
            var candidate = tokens.get(index);
            if (!candidate.isComment()) {
                return candidate;
            }
        }
        return null;
    }

    Token lastTokenBefore(long offset) {
        int previous = indexAtOrAfter(offset) - 1;
        return previous >= 0 && tokens.get(previous).end() <= offset ? tokens.get(previous) : null;
    }

    Token lastCodeBefore(long offset) {
        for (int index = indexAtOrAfter(offset) - 1; index >= 0; index--) {
            var token = tokens.get(index);
            if (token.end() <= offset && !token.isComment()) {
                return token;
            }
        }
        return null;
    }

    List<Token> tokensIn(long start, long end) {
        return tokens.subList(indexAtOrAfter(start), indexAtOrAfter(end));
    }

    private int indexAtOrAfter(long offset) {
        int begin = 0;
        int end = tokens.size();
        while (begin < end) {
            int middle = (begin + end) >>> 1;
            if (tokens.get(middle).start() < offset) {
                begin = middle + 1;
            } else {
                end = middle;
            }
        }
        return begin;
    }

    String raw(Token token) {
        return source.substring(token.start(), token.end());
    }

    private static int quotedEnd(String source, int start, String terminator) {
        for (int position = start; position < source.length(); position++) {
            if (source.charAt(position) == '\\') {
                position++;
            } else if (source.startsWith(terminator, position)) {
                return position + terminator.length();
            }
        }
        return source.length();
    }
}
