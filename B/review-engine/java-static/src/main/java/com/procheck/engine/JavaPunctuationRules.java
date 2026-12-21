package com.procheck.engine;

import com.procheck.engine.JavaLayoutRules.LexicalDetector;
import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.AssignmentTree;
import com.sun.source.tree.BinaryTree;
import com.sun.source.tree.BlockTree;
import com.sun.source.tree.CompoundAssignmentTree;
import com.sun.source.tree.ConditionalExpressionTree;
import com.sun.source.tree.InstanceOfTree;
import com.sun.source.tree.SwitchExpressionTree;
import com.sun.source.tree.SwitchTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.VariableTree;

import java.util.ArrayDeque;
import java.util.Map;

import static com.sun.source.tree.Tree.Kind.*;
import static java.util.Map.entry;

final class JavaPunctuationRules {
    private JavaPunctuationRules() {}

    static final class ParenthesesAndBlocks extends LexicalDetector {
        @Override public String id() { return "java.parenthesis-block-spacing"; }

        @Override void inspect(Input input, JavaSource source, String revision, String path,
                               JavaLexical lexical, Check result) {
            var open = new ArrayDeque<JavaLexical.Token>();
            for (var token : lexical.tokens) {
                if (token.isComment() || token.end() - token.start() != 1) {
                    continue;
                }
                char punctuation = source.text.charAt(token.start());
                if (punctuation == '(') {
                    open.push(token);
                } else if (punctuation == ')' && !open.isEmpty()) {
                    inspectPair(source, revision, path, lexical, result, open.pop(), token);
                }
            }
            new Symbols(source) {
                @Override public Void visitBlock(BlockTree tree, Void unused) {
                    var first = lexical.firstCodeAtOrAfter(position(source, tree));
                    if (tree.isStatic() && first != null && lexical.raw(first).equals("static")) {
                        first = lexical.firstCodeAtOrAfter(first.end());
                    }
                    inspectBrace(first);
                    return super.visitBlock(tree, unused);
                }

                @Override public Void visitSwitch(SwitchTree tree, Void unused) {
                    inspectSwitch(tree.getExpression());
                    return super.visitSwitch(tree, unused);
                }

                @Override public Void visitSwitchExpression(SwitchExpressionTree tree, Void unused) {
                    inspectSwitch(tree.getExpression());
                    return super.visitSwitchExpression(tree, unused);
                }

                private void inspectSwitch(Tree expression) {
                    var next = lexical.firstCodeAtOrAfter(ending(source, expression));
                    if (next != null && lexical.raw(next).equals(")")) {
                        next = lexical.firstCodeAtOrAfter(next.end());
                    }
                    inspectBrace(next);
                }

                private void inspectBrace(JavaLexical.Token brace) {
                    if (brace == null || !lexical.raw(brace).equals("{")) {
                        result.unknown = true;
                        return;
                    }
                    var previous = precedingCode(lexical, brace.start());
                    if (previous != null && source.line(previous.end() - 1) == source.line(brace.start())
                            && source.text.charAt(brace.start() - 1) != ' ') {
                        report(result, source, revision, path, brace, "block-space:" + symbol() + ":" + lexical.raw(previous),
                                "代码块左花括号前缺少空格", "在语句块的左花括号前保留空格。");
                    }
                }
            }.scan(source.unit, null);
        }

        private static void inspectPair(JavaSource source, String revision, String path, JavaLexical lexical,
                                        Check result, JavaLexical.Token open, JavaLexical.Token close) {
            var first = lexical.firstCodeAtOrAfter(open.end());
            if (first == null || first.start() >= close.start()) {
                return;
            }
            var last = precedingCode(lexical, close.start());
            var before = precedingCode(lexical, open.start());
            String identity = before == null ? "" : lexical.raw(before);
            int afterOpen = open.end();
            if (source.line(open.start()) == source.line(first.start()) && horizontalSpace(source.text.charAt(afterOpen))) {
                report(result, source, revision, path, open, "parenthesis-open:" + identity + ":" + lexical.raw(first),
                        "左圆括号内侧多余空格", "移除左圆括号内侧的同行空格。");
            }
            if (last != null && source.line(last.end() - 1) == source.line(close.start())
                    && horizontalSpace(source.text.charAt(close.start() - 1))) {
                report(result, source, revision, path, close, "parenthesis-close:" + identity + ":" + lexical.raw(last),
                        "右圆括号内侧多余空格", "移除右圆括号内侧的同行空格。");
            }
        }
    }

    static final class OperatorSpacing extends LexicalDetector {
        private static final Map<Tree.Kind, String> OPERATORS = Map.ofEntries(
                entry(MULTIPLY, "*"), entry(DIVIDE, "/"), entry(REMAINDER, "%"), entry(PLUS, "+"), entry(MINUS, "-"),
                entry(LEFT_SHIFT, "<<"), entry(RIGHT_SHIFT, ">>"), entry(UNSIGNED_RIGHT_SHIFT, ">>>"),
                entry(LESS_THAN, "<"), entry(GREATER_THAN, ">"), entry(LESS_THAN_EQUAL, "<="), entry(GREATER_THAN_EQUAL, ">="),
                entry(EQUAL_TO, "=="), entry(NOT_EQUAL_TO, "!="), entry(AND, "&"), entry(XOR, "^"), entry(OR, "|"),
                entry(CONDITIONAL_AND, "&&"), entry(CONDITIONAL_OR, "||"), entry(ASSIGNMENT, "="),
                entry(MULTIPLY_ASSIGNMENT, "*="), entry(DIVIDE_ASSIGNMENT, "/="), entry(REMAINDER_ASSIGNMENT, "%="),
                entry(PLUS_ASSIGNMENT, "+="), entry(MINUS_ASSIGNMENT, "-="), entry(LEFT_SHIFT_ASSIGNMENT, "<<="),
                entry(RIGHT_SHIFT_ASSIGNMENT, ">>="), entry(UNSIGNED_RIGHT_SHIFT_ASSIGNMENT, ">>>="),
                entry(AND_ASSIGNMENT, "&="), entry(XOR_ASSIGNMENT, "^="), entry(OR_ASSIGNMENT, "|="));

        @Override public String id() { return "java.operator-spacing"; }

        @Override void inspect(Input input, JavaSource source, String revision, String path,
                               JavaLexical lexical, Check result) {
            new Symbols(source) {
                @Override public Void visitBinary(BinaryTree tree, Void unused) {
                    checkBetween(tree.getLeftOperand(), tree.getRightOperand(), OPERATORS.get(tree.getKind()));
                    return super.visitBinary(tree, unused);
                }

                @Override public Void visitConditionalExpression(ConditionalExpressionTree tree, Void unused) {
                    checkBetween(tree.getCondition(), tree.getTrueExpression(), "?");
                    checkBetween(tree.getTrueExpression(), tree.getFalseExpression(), ":");
                    return super.visitConditionalExpression(tree, unused);
                }

                @Override public Void visitInstanceOf(InstanceOfTree tree, Void unused) {
                    Tree target = tree.getPattern() == null ? tree.getType() : tree.getPattern();
                    checkBetween(tree.getExpression(), target, "instanceof");
                    return super.visitInstanceOf(tree, unused);
                }

                @Override public Void visitAssignment(AssignmentTree tree, Void unused) {
                    if (getCurrentPath().getParentPath().getLeaf().getKind() != ANNOTATION) {
                        checkBetween(tree.getVariable(), tree.getExpression(), "=");
                    }
                    return super.visitAssignment(tree, unused);
                }

                @Override public Void visitCompoundAssignment(CompoundAssignmentTree tree, Void unused) {
                    checkBetween(tree.getVariable(), tree.getExpression(), OPERATORS.get(tree.getKind()));
                    return super.visitCompoundAssignment(tree, unused);
                }

                @Override public Void visitVariable(VariableTree tree, Void unused) {
                    if (tree.getInitializer() != null) {
                        long right = position(source, tree.getInitializer());
                        var operator = precedingCode(lexical, right);
                        if (operator != null && lexical.raw(operator).equals("=")) {
                            var left = precedingCode(lexical, operator.start());
                            if (left != null) {
                                checkSpacing(operator, "=", left.end(), right,
                                        "declaration:" + tree.getName());
                            }
                        }
                    }
                    return super.visitVariable(tree, unused);
                }

                private void checkBetween(Tree left, Tree right, String operatorText) {
                    if (operatorText == null) {
                        return;
                    }
                    long start = ending(source, left);
                    long end = position(source, right);
                    var operator = lexical.firstCodeAtOrAfter(start);
                    if (start < 0 || operator == null || operator.start() + operatorText.length() > end
                            || !source.text.startsWith(operatorText, operator.start())) {
                        result.unknown = true;
                        return;
                    }
                    checkSpacing(operator, operatorText, start, end, left + ":" + right);
                }

                private void checkSpacing(JavaLexical.Token operator, String operatorText, long left, long right,
                                          String operandKey) {
                    int start = operator.start();
                    int end = start + operatorText.length();
                    boolean leftBad = source.line(left - 1) == source.line(start)
                            && !singleSpace(source.text, start - 1, -1);
                    boolean rightBad = source.line(right) == source.line(end - 1)
                            && !singleSpace(source.text, end, 1);
                    if (leftBad || rightBad) {
                        report(result, source, revision, path, operator,
                                "operator-space:" + symbol() + ":" + operatorText + ":" + operandKey,
                                "运算符间距不规范", "在运算符 " + operatorText + " 同行的对应侧保留一个普通空格。");
                    }
                }
            }.scan(source.unit, null);
        }

        private static boolean singleSpace(String source, int position, int direction) {
            int outside = position + direction;
            return position >= 0 && position < source.length() && source.charAt(position) == ' '
                    && (outside < 0 || outside >= source.length() || !horizontalSpace(source.charAt(outside)));
        }
    }

    private static JavaLexical.Token precedingCode(JavaLexical lexical, long offset) {
        int begin = 0;
        int end = lexical.tokens.size();
        while (begin < end) {
            int middle = (begin + end) >>> 1;
            if (lexical.tokens.get(middle).end() <= offset) {
                begin = middle + 1;
            } else {
                end = middle;
            }
        }
        for (int index = begin - 1; index >= 0; index--) {
            var candidate = lexical.tokens.get(index);
            if (!candidate.isComment()) {
                return candidate;
            }
        }
        return null;
    }

    private static long position(JavaSource source, Tree tree) {
        return source.positions.getStartPosition(source.unit, tree);
    }

    private static long ending(JavaSource source, Tree tree) {
        return source.positions.getEndPosition(source.unit, tree);
    }

    private static boolean horizontalSpace(char character) {
        return character == ' ' || character == '\t' || character == '\f';
    }

    private static void report(Check result, JavaSource source, String revision, String path, JavaLexical.Token token,
                               String identity, String title, String guidance) {
        int line = source.line(token.start());
        result.hits.add(new Hit(identity, title, guidance, "修正源码间距后复扫。",
                Review.evidence(revision, path, source.text, line, line, null)));
    }
}
