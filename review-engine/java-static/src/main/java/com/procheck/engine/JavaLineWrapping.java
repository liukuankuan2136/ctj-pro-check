package com.procheck.engine;

import com.procheck.engine.JavaLayoutRules.LexicalDetector;
import com.procheck.engine.JavaLexical.Token;
import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.AssignmentTree;
import com.sun.source.tree.BinaryTree;
import com.sun.source.tree.CompoundAssignmentTree;
import com.sun.source.tree.ConditionalExpressionTree;
import com.sun.source.tree.MemberSelectTree;
import com.sun.source.tree.MethodInvocationTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.tree.NewClassTree;
import com.sun.source.tree.StatementTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.VariableTree;

import java.nio.charset.StandardCharsets;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

final class JavaLineWrapping extends LexicalDetector {
    private static final int MAX_CHARACTERS = 120;
    private static final int CONTINUATION_INDENT = 4;

    @Override public String id() { return "java.line-wrapping"; }

    @Override void inspect(Input input, JavaSource source, String revision, String path,
                           JavaLexical lexical, Check result) {
        String[] lines = source.text.split("\n", -1);
        for (int index = 0; index < lines.length; index++) {
            var line = lines[index];
            int characters = line.codePointCount(0, line.length());
            if (characters > MAX_CHARACTERS) {
                publish(result, source, revision, path, index + 1, null, "width:" + line.strip(), "width",
                        "源码物理行超过 120 个字符。", Map.of("characters", characters,
                                "displayColumns", displayColumns(line),
                                "utf8Bytes", line.getBytes(StandardCharsets.UTF_8).length, "limit", MAX_CHARACTERS));
            }
        }
        new Symbols(source) {
            final HashSet<Integer> checkedIndent = new HashSet<>();

            @Override public Void visitBinary(BinaryTree tree, Void unused) {
                operator(tree.getLeftOperand(), tree.getRightOperand());
                return super.visitBinary(tree, unused);
            }

            @Override public Void visitAssignment(AssignmentTree tree, Void unused) {
                operator(tree.getVariable(), tree.getExpression());
                return super.visitAssignment(tree, unused);
            }

            @Override public Void visitCompoundAssignment(CompoundAssignmentTree tree, Void unused) {
                operator(tree.getVariable(), tree.getExpression());
                return super.visitCompoundAssignment(tree, unused);
            }

            @Override public Void visitConditionalExpression(ConditionalExpressionTree tree, Void unused) {
                operator(tree.getCondition(), tree.getTrueExpression());
                operator(tree.getTrueExpression(), tree.getFalseExpression());
                return super.visitConditionalExpression(tree, unused);
            }

            @Override public Void visitVariable(VariableTree tree, Void unused) {
                if (tree.getInitializer() != null) {
                    long initial = start(tree.getInitializer());
                    var equal = lexical.lastCodeBefore(initial);
                    if (equal != null && lexical.raw(equal).equals("=")) {
                        var name = lexical.lastCodeBefore(equal.start());
                        if (name != null) {
                            between(name.end(), initial);
                        }
                    }
                }
                return super.visitVariable(tree, unused);
            }

            @Override public Void visitMethodInvocation(MethodInvocationTree tree, Void unused) {
                var select = tree.getMethodSelect();
                arguments(end(select), tree.getArguments());
                if (select instanceof MemberSelectTree member) {
                    var receiver = member.getExpression();
                    var next = lexical.firstCodeAtOrAfter(end(receiver));
                    if (next != null && lexical.raw(next).equals(".")) {
                        var memberStart = lexical.firstCodeAtOrAfter(next.end());
                        if (memberStart != null && memberStart.start() < end(member)) {
                            if (line(next) < line(memberStart)) {
                                hit(next, "dot", "调用点折行时应与后续成员一起移到下一行。", Map.of());
                            } else if (source.end(receiver) < line(next)) {
                                indent(next);
                            }
                        }
                    }
                }
                return super.visitMethodInvocation(tree, unused);
            }

            @Override public Void visitNewClass(NewClassTree tree, Void unused) {
                arguments(end(tree.getIdentifier()), tree.getArguments());
                return super.visitNewClass(tree, unused);
            }

            @Override public Void visitMethod(MethodTree tree, Void unused) {
                // 从名称找左括号，跳过声明前的注解。record 的紧凑构造器没有参数括号。
                if (tree.getReturnType() != null) {
                    var name = lexical.firstCodeAtOrAfter(end(tree.getReturnType()));
                    if (name != null && lexical.raw(name).contentEquals(tree.getName())) {
                        arguments(name.end(), tree.getParameters());
                    }
                } else if (!tree.getParameters().isEmpty()) {
                    var open = lexical.lastCodeBefore(start(tree.getParameters().get(0)));
                    if (open != null && lexical.raw(open).equals("(")) {
                        var name = lexical.lastCodeBefore(open.start());
                        if (name != null) {
                            arguments(name.end(), tree.getParameters());
                        }
                    }
                }
                return super.visitMethod(tree, unused);
            }

            private void arguments(long nameEnd, List<? extends Tree> values) {
                if (nameEnd < 1) {
                    return;
                }
                var open = lexical.firstCodeAtOrAfter(nameEnd);
                if (open == null || !lexical.raw(open).equals("(")) {
                    return;
                }
                if (source.line(nameEnd - 1) < line(open)) {
                    hit(open, "parenthesis", "左括号应跟随方法或构造器名称同行。", Map.of());
                }
                long previousEnd = open.end();
                for (int index = 0; index < values.size(); index++) {
                    Tree value = values.get(index);
                    var first = lexical.firstCodeAtOrAfter(start(value));
                    if (first != null && line(first) > source.line(previousEnd - 1)) {
                        if (index > 0) {
                            var comma = lexical.firstCodeAtOrAfter(previousEnd);
                            if (comma != null && lexical.raw(comma).equals(",")
                                    && line(comma) > source.line(previousEnd - 1)) {
                                hit(comma, "comma", "参数折行应从前一个参数的逗号之后开始。", Map.of());
                            }
                        }
                        indent(first);
                    }
                    previousEnd = end(value);
                }
            }

            private void operator(Tree left, Tree right) {
                between(end(left), start(right));
            }

            private void between(long leftEnd, long rightStart) {
                if (leftEnd < 1 || rightStart < leftEnd
                        || source.line(leftEnd - 1) == source.line(rightStart)) {
                    return;
                }
                var operator = lexical.firstCodeAtOrAfter(leftEnd);
                if (operator == null || operator.start() >= rightStart) {
                    return;
                }
                if (line(operator) < source.line(rightStart)) {
                    hit(operator, "operator", "折行时运算符应与后续表达式同行。", Map.of());
                } else {
                    indent(operator);
                }
            }

            private void indent(Token token) {
                int line = line(token);
                var root = getCurrentPath();
                while (root.getParentPath() != null && !(root.getLeaf() instanceof StatementTree)
                        && !(root.getLeaf() instanceof MethodTree)) {
                    root = root.getParentPath();
                }
                int baseline = source.start(root.getLeaf());
                if (baseline >= line || !checkedIndent.add(line)) {
                    return;
                }
                int expected = leadingColumns(lines[baseline - 1]) + CONTINUATION_INDENT;
                int actual = leadingColumns(lines[line - 1]);
                if (actual != expected) {
                    hit(token, "indent", "续行应比起始行多缩进四列，后续续行保持一致。",
                            Map.of("expectedColumns", expected, "actualColumns", actual));
                }
            }

            private long start(Tree tree) { return source.positions.getStartPosition(source.unit, tree); }
            private long end(Tree tree) { return source.positions.getEndPosition(source.unit, tree); }
            private int line(Token token) { return source.line(token.start()); }

            private void hit(Token token, String check, String message, Map<String, Object> details) {
                int line = line(token);
                String key = symbol() + ":" + check + ":" + lines[line - 1].strip();
                publish(result, source, revision, path, line, symbol(), key, check, message, details);
            }
        }.scan(source.unit, null);
    }

    private static void publish(Check result, JavaSource source, String revision, String path, int line,
                                String symbol, String key, String check, String message, Map<String, Object> details) {
        var evidence = Review.evidence(revision, path, source.text, line, line, symbol);
        var metadata = new LinkedHashMap<>(details);
        metadata.put("check", check);
        result.hits.add(new Hit("line-wrapping:" + key, "Java 行宽或折行不规范", message, "按续行位置和缩进调整源码。",
                List.of(evidence), List.of(evidence), null, null, metadata));
    }

    private static int leadingColumns(String line) {
        int length = 0;
        while (length < line.length() && (line.charAt(length) == ' ' || line.charAt(length) == '\t')) {
            length++;
        }
        return displayColumns(line.substring(0, length));
    }

    // 显示宽度仅供定位，120 字符的判定独立于字体、制表宽度和 UTF-8 编码。
    private static int displayColumns(String line) {
        int columns = 0;
        for (int index = 0; index < line.length();) {
            int character = line.codePointAt(index);
            index += Character.charCount(character);
            if (character == '\t') {
                columns += 4 - columns % 4;
            } else if (Character.getType(character) != Character.NON_SPACING_MARK) {
                var script = Character.UnicodeScript.of(character);
                columns += switch (script) {
                    case HAN, HIRAGANA, KATAKANA, HANGUL -> 2;
                    default -> 1;
                };
            }
        }
        return columns;
    }
}
