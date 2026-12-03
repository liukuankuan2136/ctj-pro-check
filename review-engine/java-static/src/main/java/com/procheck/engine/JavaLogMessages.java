package com.procheck.engine;

import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.BinaryTree;
import com.sun.source.tree.CatchTree;
import com.sun.source.tree.ClassTree;
import com.sun.source.tree.ConditionalExpressionTree;
import com.sun.source.tree.LambdaExpressionTree;
import com.sun.source.tree.LiteralTree;
import com.sun.source.tree.MemberSelectTree;
import com.sun.source.tree.MethodInvocationTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.tree.ParenthesizedTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.TypeCastTree;
import com.sun.source.tree.UnaryTree;
import com.sun.source.util.TreePath;
import com.sun.source.util.TreePathScanner;

import javax.lang.model.element.Element;
import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.VariableElement;
import java.util.List;
import java.util.Objects;
import java.util.Set;

import static com.procheck.engine.JavaLoggingRules.owner;
import static com.procheck.engine.JavaLoggingRules.simpleName;
import static com.procheck.engine.JavaLoggingRules.unresolved;

/** 按已解析的日志门面签名定位消息参数和 catch 中的异常对象。 */
final class JavaLogMessages {
    private static final Set<String> FACADES = Set.of("org.slf4j.Logger", "org.slf4j.spi.LoggingEventBuilder",
            "org.apache.commons.logging.Log");
    private static final Set<String> LOG_OPERATIONS = Set.of("trace", "debug", "info", "warn", "error", "fatal", "log");
    private static final Set<Tree.Kind> CONSTANT_BINARY = Set.of(Tree.Kind.MULTIPLY, Tree.Kind.DIVIDE,
            Tree.Kind.REMAINDER, Tree.Kind.PLUS, Tree.Kind.MINUS, Tree.Kind.LEFT_SHIFT, Tree.Kind.RIGHT_SHIFT,
            Tree.Kind.UNSIGNED_RIGHT_SHIFT, Tree.Kind.LESS_THAN, Tree.Kind.GREATER_THAN, Tree.Kind.LESS_THAN_EQUAL,
            Tree.Kind.GREATER_THAN_EQUAL, Tree.Kind.EQUAL_TO, Tree.Kind.NOT_EQUAL_TO, Tree.Kind.AND, Tree.Kind.XOR,
            Tree.Kind.OR, Tree.Kind.CONDITIONAL_AND, Tree.Kind.CONDITIONAL_OR);
    private static final Set<Tree.Kind> CONSTANT_UNARY = Set.of(Tree.Kind.UNARY_PLUS, Tree.Kind.UNARY_MINUS,
            Tree.Kind.BITWISE_COMPLEMENT, Tree.Kind.LOGICAL_COMPLEMENT);

    private JavaLogMessages() {}

    private record Call(MethodInvocationTree tree, TreePath path, ExecutableElement target, String symbol) {
        List<TreePath> arguments() {
            return tree.getArguments().stream().map(argument -> new TreePath(path, argument)).toList();
        }
    }

    abstract static class FacadeDetector extends JavaLoggingRules.ProductionDetector {
        @Override String coverageGap() { return "日志门面调用或参数符号未能在固定源码中确定"; }

        @Override final Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            boolean hasImport = source.unit.getImports().stream().map(item -> item.getQualifiedIdentifier().toString())
                    .anyMatch(JavaLogMessages::facadeImport);
            new Symbols(source) {
                @Override public Void visitMethodInvocation(MethodInvocationTree node, Void unused) {
                    var selection = new TreePath(getCurrentPath(), node.getMethodSelect());
                    if (LOG_OPERATIONS.contains(simpleName(node.getMethodSelect())) && appliesAt(getCurrentPath(), source)) {
                        var target = source.element(selection);
                        if (target instanceof ExecutableElement method && !unresolved(source, selection)
                                && FACADES.contains(owner(method))) {
                            inspect(new Call(node, getCurrentPath(), method, symbol()), source, revision, path, result);
                        } else if (unresolved(source, selection) && (hasImport
                                || FACADES.stream().anyMatch(node.getMethodSelect().toString()::startsWith))) {
                            result.unknown = true;
                        }
                    }
                    return super.visitMethodInvocation(node, unused);
                }
            }.scan(source.unit, null);
            return result;
        }

        boolean appliesAt(TreePath operation, JavaSource source) { return true; }

        abstract void inspect(Call call, JavaSource source, String revision, String path, Check result);
    }

    static final class Parameterized extends FacadeDetector {
        @Override public String id() { return "java.log-parameterized-message"; }

        @Override void inspect(Call call, JavaSource source, String revision, String path, Check result) {
            int position = messageIndex(call.target());
            var arguments = call.arguments();
            if (position < 0 || position >= arguments.size()) {
                return;
            }
            var expression = unwrapped(arguments.get(position));
            Tree argument = expression.getLeaf();
            if (argument.getKind() != Tree.Kind.PLUS) {
                return;
            }
            if (unresolved(source, expression)) {
                result.unknown = true;
                return;
            }
            var type = source.type(expression);
            if (type.toString().equals("java.lang.String") && !constant(expression, source)) {
                result.hits.add(new Hit("log-message-concat:" + call.symbol() + ":" + call.target().getSimpleName(),
                        "日志消息使用运行时字符串拼接", "日志门面的消息参数在日志级别过滤前进行拼接。",
                        "使用日志门面的消息模板或已登记的惰性接口，保留 Throwable 参数。",
                        Review.evidence(revision, path, source.text, source.start(argument), source.end(argument),
                                call.symbol())));
            }
        }
    }

    static final class ExceptionContext extends FacadeDetector {
        @Override public String id() { return "java.log-catch-throwable"; }

        @Override boolean appliesAt(TreePath operation, JavaSource source) {
            return surroundingException(operation, source) != null;
        }

        @Override void inspect(Call call, JavaSource source, String revision, String path, Check result) {
            var caught = surroundingException(call.path(), source);
            var arguments = call.arguments();
            if (caught == null || arguments.isEmpty()
                    || caught.equals(source.element(unwrapped(arguments.get(arguments.size() - 1))))) {
                return;
            }
            var reduced = arguments.stream().map(argument -> messageOf(argument, source, caught))
                    .filter(Objects::nonNull).findFirst().orElse(null);
            if (reduced != null) {
                result.hits.add(new Hit("log-caught-message:" + call.symbol() + ":" + call.target().getSimpleName(),
                        "捕获的异常仅记录消息，缺少堆栈",
                        "日志提取当前 catch 参数的消息，日志调用末尾缺少该异常对象。",
                        "把原 Throwable 作为日志门面的异常参数，并保留必要且已脱敏的操作上下文。",
                        Review.evidence(revision, path, source.text, source.start(reduced), source.end(reduced),
                                call.symbol())));
            }
        }
    }

    private static boolean facadeImport(String imported) {
        return FACADES.contains(imported) || imported.equals("org.slf4j.*")
                || imported.equals("org.slf4j.spi.*") || imported.equals("org.apache.commons.logging.*");
    }

    private static int messageIndex(ExecutableElement target) {
        var parameters = target.getParameters();
        if (parameters.isEmpty()) {
            return -1;
        }
        String first = parameters.get(0).asType().toString();
        if (first.equals("java.lang.String") || first.equals("java.lang.Object")) {
            return 0;
        }
        return first.equals("org.slf4j.Marker") ? 1 : -1;
    }

    private static TreePath unwrapped(TreePath path) {
        while (path.getLeaf() instanceof ParenthesizedTree parentheses) {
            path = new TreePath(path, parentheses.getExpression());
        }
        return path;
    }

    private static boolean constant(TreePath path, JavaSource source) {
        var candidate = unwrapped(path);
        var expression = candidate.getLeaf();
        if (expression instanceof LiteralTree) {
            return true;
        }
        if (expression instanceof BinaryTree binary) {
            return CONSTANT_BINARY.contains(binary.getKind())
                    && constant(new TreePath(candidate, binary.getLeftOperand()), source)
                    && constant(new TreePath(candidate, binary.getRightOperand()), source);
        }
        if (expression instanceof UnaryTree unary) {
            return CONSTANT_UNARY.contains(unary.getKind())
                    && constant(new TreePath(candidate, unary.getExpression()), source);
        }
        if (expression instanceof ConditionalExpressionTree conditional) {
            return constant(new TreePath(candidate, conditional.getCondition()), source)
                    && constant(new TreePath(candidate, conditional.getTrueExpression()), source)
                    && constant(new TreePath(candidate, conditional.getFalseExpression()), source);
        }
        if (expression instanceof TypeCastTree cast) {
            return constant(new TreePath(candidate, cast.getExpression()), source);
        }
        return source.element(candidate) instanceof VariableElement value && value.getConstantValue() != null;
    }

    private static Element surroundingException(TreePath operation, JavaSource source) {
        TreePath previous = operation;
        for (var parent = operation.getParentPath(); parent != null; parent = parent.getParentPath()) {
            if (parent.getLeaf() instanceof CatchTree block && previous.getLeaf() == block.getBlock()) {
                return source.element(new TreePath(parent, block.getParameter()));
            }
            if (parent.getLeaf() instanceof LambdaExpressionTree || parent.getLeaf() instanceof MethodTree
                    || parent.getLeaf() instanceof ClassTree) {
                break;
            }
            previous = parent;
        }
        return null;
    }

    private static Tree messageOf(TreePath argument, JavaSource source, Element caught) {
        var scanner = new TreePathScanner<Tree, Void>() {
            @Override public Tree visitMethodInvocation(MethodInvocationTree call, Void unused) {
                if (call.getMethodSelect() instanceof MemberSelectTree member && call.getArguments().isEmpty()
                        && Set.of("getMessage", "getLocalizedMessage").contains(member.getIdentifier().toString())) {
                    var selection = new TreePath(getCurrentPath(), member);
                    var receiver = unwrapped(new TreePath(selection, member.getExpression()));
                    if (caught.equals(source.element(receiver)) && owner(source.element(selection)).equals("java.lang.Throwable")) {
                        return call;
                    }
                }
                return super.visitMethodInvocation(call, unused);
            }

            @Override public Tree visitLambdaExpression(LambdaExpressionTree tree, Void unused) { return null; }
            @Override public Tree visitClass(ClassTree tree, Void unused) { return null; }
            @Override public Tree reduce(Tree first, Tree second) { return first != null ? first : second; }
        };
        return scanner.scan(argument, null);
    }
}
