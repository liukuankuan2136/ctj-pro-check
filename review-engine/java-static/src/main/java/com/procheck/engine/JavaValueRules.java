package com.procheck.engine;

import com.procheck.engine.JavaRules.AttributedDetector;
import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.BinaryTree;
import com.sun.source.tree.LiteralTree;
import com.sun.source.tree.MemberSelectTree;
import com.sun.source.tree.MethodInvocationTree;
import com.sun.source.tree.NewClassTree;
import com.sun.source.tree.ParenthesizedTree;
import com.sun.source.tree.Tree;
import com.sun.source.util.TreePath;

import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.TypeElement;
import javax.lang.model.element.VariableElement;
import javax.lang.model.type.TypeKind;
import java.util.Set;

final class JavaValueRules {
    private JavaValueRules() {}

    static final class WeekYearPattern extends AttributedDetector {
        private static final String SIMPLE_FORMAT = "java.text.SimpleDateFormat";
        private static final String FORMATTER = "java.time.format.DateTimeFormatter";
        private static final String BUILDER = "java.time.format.DateTimeFormatterBuilder";
        private static final Set<String> METHODS = Set.of("applyPattern", "applyLocalizedPattern", "ofPattern", "appendPattern");

        @Override public String id() { return "java.date-year-pattern"; }
        @Override String coverageGap() { return "日期格式器归属、动态格式串或本地化格式符无法从固定源码确定"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            new Symbols(source) {
                @Override public Void visitNewClass(NewClassTree tree, Void unused) {
                    if (!tree.getArguments().isEmpty()) {
                        var identifier = new TreePath(getCurrentPath(), tree.getIdentifier());
                        var element = source.element(identifier);
                        if (element instanceof TypeElement type && !unresolved(source, identifier)
                                && type.getQualifiedName().contentEquals(SIMPLE_FORMAT)) {
                            inspect(tree.getArguments().get(0), SIMPLE_FORMAT);
                        } else if (typeName(tree.getIdentifier()).equals("SimpleDateFormat") && unresolved(source, identifier)) {
                            result.unknown = true;
                        }
                    }
                    return super.visitNewClass(tree, unused);
                }

                @Override public Void visitMethodInvocation(MethodInvocationTree tree, Void unused) {
                    String name = typeName(tree.getMethodSelect());
                    if (!METHODS.contains(name) || tree.getArguments().isEmpty()) {
                        return super.visitMethodInvocation(tree, unused);
                    }
                    var target = new TreePath(getCurrentPath(), tree.getMethodSelect());
                    var element = source.element(target);
                    if (element instanceof ExecutableElement method && method.getEnclosingElement() instanceof TypeElement type) {
                        String owner = type.getQualifiedName().toString();
                        if (owner.equals(SIMPLE_FORMAT) && name.equals("applyLocalizedPattern")) {
                            result.unknown = true;
                        } else if (owner.equals(SIMPLE_FORMAT) && name.equals("applyPattern")
                                || owner.equals(FORMATTER) && name.equals("ofPattern")
                                || owner.equals(BUILDER) && name.equals("appendPattern")) {
                            inspect(tree.getArguments().get(0), owner + "." + name);
                        }
                    } else if (unresolved(source, target)) {
                        result.unknown = true;
                    }
                    return super.visitMethodInvocation(tree, unused);
                }

                private void inspect(Tree patternArgument, String api) {
                    Object value = constant(source, new TreePath(getCurrentPath(), patternArgument));
                    if (!(value instanceof String pattern) || quotedAtEnd(pattern)) {
                        result.unknown = true;
                    } else if (hasWeekYear(pattern)) {
                        result.hits.add(new Hit("week-year:" + symbol() + ":" + api,
                                "日期格式使用周年字段 Y", "日期格式中的未加引号的大写 Y 表示基于周的年份。",
                                "日历年使用小写 y。跨年周的行为应加入回归测试。",
                                Review.evidence(revision, path, source.text, source.start(patternArgument),
                                        source.end(patternArgument), symbol())));
                    }
                }
            }.scan(source.unit, null);
            return result;
        }

        private static boolean quotedAtEnd(String format) {
            return format.chars().filter(character -> character == '\'').count() % 2 != 0;
        }

        private static boolean hasWeekYear(String format) {
            boolean quoted = false;
            for (int index = 0; index < format.length(); index++) {
                char character = format.charAt(index);
                // 连续两个单引号会翻转两次，后续字符仍处于原先的引号状态。
                if (character == '\'') {
                    quoted = !quoted;
                } else if (character == 'Y' && !quoted) {
                    return true;
                }
            }
            return false;
        }
    }

    static final class EmptyCollection extends AttributedDetector {
        private static final Set<Tree.Kind> COMPARISONS = Set.of(Tree.Kind.EQUAL_TO, Tree.Kind.NOT_EQUAL_TO,
                Tree.Kind.GREATER_THAN, Tree.Kind.GREATER_THAN_EQUAL, Tree.Kind.LESS_THAN, Tree.Kind.LESS_THAN_EQUAL);

        @Override public String id() { return "java.collection-is-empty"; }
        @Override String coverageGap() { return "无法解析与零比较的 size() 方法或确认接收者的集合类型"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            var containers = Set.of(source.elements.getTypeElement("java.util.Collection"), source.elements.getTypeElement("java.util.Map"));
            new Symbols(source) {
                @Override public Void visitBinary(BinaryTree tree, Void unused) {
                    if (COMPARISONS.contains(tree.getKind())) {
                        var left = unwrap(new TreePath(getCurrentPath(), tree.getLeftOperand()));
                        var right = unwrap(new TreePath(getCurrentPath(), tree.getRightOperand()));
                        if (zero(constant(source, right))) {
                            inspect(tree, left, true);
                        } else if (zero(constant(source, left))) {
                            inspect(tree, right, false);
                        }
                    }
                    return super.visitBinary(tree, unused);
                }

                private void inspect(BinaryTree comparison, TreePath candidate, boolean sizeOnLeft) {
                    if (!(candidate.getLeaf() instanceof MethodInvocationTree invocation)
                            || !invocation.getArguments().isEmpty() || !typeName(invocation.getMethodSelect()).equals("size")) {
                        return;
                    }
                    boolean empty = switch (comparison.getKind()) {
                        case EQUAL_TO -> true;
                        case LESS_THAN_EQUAL -> sizeOnLeft;
                        case GREATER_THAN_EQUAL -> !sizeOnLeft;
                        default -> false;
                    };
                    boolean nonempty = comparison.getKind() == Tree.Kind.NOT_EQUAL_TO
                            || (sizeOnLeft ? comparison.getKind() == Tree.Kind.GREATER_THAN : comparison.getKind() == Tree.Kind.LESS_THAN);
                    if (!empty && !nonempty) {
                        return;
                    }
                    var select = new TreePath(candidate, invocation.getMethodSelect());
                    if (!(source.element(select) instanceof ExecutableElement method)) {
                        result.unknown |= unresolved(source, select);
                        return;
                    }
                    var receiver = invocation.getMethodSelect() instanceof MemberSelectTree member
                            ? source.type(new TreePath(select, member.getExpression())) : method.getEnclosingElement().asType();
                    if (receiver == null || receiver.getKind() == TypeKind.ERROR) {
                        result.unknown = true;
                    } else if (method.getReturnType().getKind() == TypeKind.INT && containers.stream()
                            .anyMatch(container -> source.types.isAssignable(source.types.erasure(receiver),
                                    source.types.erasure(container.asType())))) {
                        String replacement = nonempty ? "!isEmpty()" : "isEmpty()";
                        result.hits.add(new Hit("collection-empty:" + symbol() + ":" + invocation + ":" + nonempty,
                                "集合判空使用 size()", "与零的比较用于判断集合或 Map 是否为空。",
                                "使用接收者的 " + replacement + " 表达相同条件。",
                                Review.evidence(revision, path, source.text, source.start(comparison),
                                        source.end(comparison), symbol())));
                    }
                }
            }.scan(source.unit, null);
            return result;
        }

        private static boolean zero(Object value) {
            if (value instanceof Character character) {
                return character == 0;
            }
            return value instanceof Number number && number.doubleValue() == 0;
        }
    }

    private static String typeName(Tree tree) {
        if (tree instanceof MemberSelectTree member) {
            return member.getIdentifier().toString();
        }
        return tree.toString();
    }

    private static boolean unresolved(JavaSource source, TreePath path) {
        var type = source.type(path);
        return type == null || type.getKind() == TypeKind.ERROR;
    }

    private static TreePath unwrap(TreePath path) {
        while (path.getLeaf() instanceof ParenthesizedTree parenthesized) {
            path = new TreePath(path, parenthesized.getExpression());
        }
        return path;
    }

    private static Object constant(JavaSource source, TreePath path) {
        var expression = unwrap(path);
        if (expression.getLeaf() instanceof LiteralTree literal) {
            return literal.getValue();
        }
        if (expression.getLeaf() instanceof BinaryTree sum && sum.getKind() == Tree.Kind.PLUS) {
            Object left = constant(source, new TreePath(expression, sum.getLeftOperand()));
            Object right = constant(source, new TreePath(expression, sum.getRightOperand()));
            if (left != null && right != null && (left instanceof String || right instanceof String)) {
                return left.toString() + right;
            }
        } else if (source.element(expression) instanceof VariableElement variable) {
            return variable.getConstantValue();
        }
        return null;
    }
}
