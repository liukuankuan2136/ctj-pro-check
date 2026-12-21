package com.procheck.engine;

import com.sun.source.tree.*;
import com.sun.source.util.TreePath;
import com.sun.source.util.TreePathScanner;

import javax.lang.model.element.Element;
import javax.lang.model.element.ElementKind;
import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.Modifier;
import javax.lang.model.element.TypeElement;
import javax.lang.model.type.TypeKind;
import java.util.EnumSet;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

final class JavaTestAutomation extends JavaRules.AttributedDetector {
    private static final Set<String> ASSERTION_OWNERS = Set.of("org.junit.Assert", "junit.framework.Assert",
            "junit.framework.TestCase", "org.junit.jupiter.api.Assertions", "org.testng.Assert", "org.testng.AssertJUnit");
    private static final Set<String> ASSERTIONS = Set.of("assertEquals", "assertNotEquals", "assertArrayEquals",
            "assertIterableEquals", "assertLinesMatch", "assertSame", "assertNotSame", "assertNull", "assertNotNull",
            "assertTrue", "assertFalse", "assertThat", "fail", "assertThrows", "assertThrowsExactly",
            "expectThrows", "assertDoesNotThrow", "assertTimeout", "assertTimeoutPreemptively");
    private static final Set<String> ASSERT_THAT_OWNERS = Set.of("org.assertj.core.api.Assertions",
            "org.assertj.core.api.BDDAssertions", "org.hamcrest.MatcherAssert");
    private static final Set<String> INPUT_TYPES = Set.of("java.util.Scanner", "java.io.InputStream", "java.io.Reader",
            "java.io.BufferedReader", "java.io.InputStreamReader", "java.io.BufferedInputStream", "java.io.DataInputStream");

    @Override public String id() { return "java.unit-test-automation"; }
    @Override String coverageGap() { return "测试框架、调用或控制流无法完整解析，需当前用例的 CI 断言和交互记录"; }
    @Override String sourceScopeGap() { return "源码不在 Java 测试源码目录"; }

    @Override boolean applicableSource(Review.Input input, String path) {
        return JavaTestRules.allowedPath(input, path);
    }

    @Override JavaRules.Check check(Review.Input input, JavaSource source, String revision, String path) {
        var result = new JavaRules.Check();
        var analyzer = new Analyzer(source);
        new JavaRules.Symbols(source) {
            @Override public Void visitMethod(MethodTree method, Void unused) {
                var current = getCurrentPath();
                var annotations = method.getModifiers().getAnnotations().stream()
                        .map(a -> JavaTestRules.annotationName(source, current, a)).toList();
                if (method.getBody() != null && (annotations.stream().anyMatch(a -> a != null
                        && JavaTestRules.TEST_ANNOTATIONS.contains(a)) || testNgTest(source, current, method))) {
                    String test = caseName(source, current, method, symbol());
                    boolean expectedException = method.getModifiers().getAnnotations().stream()
                            .anyMatch(a -> expectedException(source, current, a));
                    var outcomes = analyzer.method(current, expectedException);
                    if (outcomes.contains(State.INTERACTIVE) || outcomes.contains(State.PLAIN)) {
                        String reason = outcomes.contains(State.INTERACTIVE) ? "测试读取控制台或标准输入"
                                : "存在执行到返回或方法结束仍未自动断言的路径";
                        var location = Review.evidence(revision, path, source.text, source.start(method),
                                source.end(method), test);
                        result.hits.add(new Review.Hit("unit-test-automation:" + test, "单元测试依赖交互或缺少自动断言",
                                reason, "使用可控输入和自动断言，在无交互 CI 验证此用例。",
                                location));
                    }
                    result.unknown |= outcomes.contains(State.UNKNOWN);
                } else if (method.getModifiers().getAnnotations().stream().anyMatch(a ->
                        JavaTestRules.TEST_NAMES.contains(a.getAnnotationType().toString())
                                && JavaTestRules.annotationName(source, current, a) == null)) {
                    result.unknown = true;
                }
                return super.visitMethod(method, unused);
            }
        }.scan(source.unit, null);
        return result;
    }

    private static boolean testNgTest(JavaSource source, TreePath current, MethodTree method) {
        var parent = current.getParentPath();
        return method.getReturnType() != null && method.getModifiers().getFlags().contains(Modifier.PUBLIC)
                && parent.getLeaf() instanceof ClassTree type && type.getModifiers().getAnnotations().stream()
                .anyMatch(a -> JavaTestRules.TESTNG.equals(JavaTestRules.annotationName(source, parent, a)));
    }

    private static boolean expectedException(JavaSource source, TreePath path, AnnotationTree annotation) {
        String name = JavaTestRules.annotationName(source, path, annotation);
        return ("org.junit.Test".equals(name) || JavaTestRules.TESTNG.equals(name))
                && annotation.getArguments().stream().anyMatch(a -> a instanceof AssignmentTree option
                && (option.getVariable().toString().equals("expected")
                || option.getVariable().toString().equals("expectedExceptions"))
                && !option.getExpression().toString().endsWith("None.class")
                && !"{}".equals(option.getExpression().toString()));
    }

    private static String caseName(JavaSource source, TreePath path, MethodTree method, String owner) {
        if (source.element(path) instanceof ExecutableElement executable
                && executable.getEnclosingElement() instanceof TypeElement type) {
            return type.getQualifiedName() + "#" + method.getName() + "(" + String.join(",",
                    executable.getParameters().stream().map(p -> source.types.erasure(p.asType()).toString()).toList()) + ")";
        }
        return owner.replace('/', '.') + "#" + method.getName() + "(" + String.join(",",
                method.getParameters().stream().map(p -> p.getType().toString()).toList()) + ")";
    }

    private enum State { PLAIN, UNKNOWN, ASSERTED, INTERACTIVE }

    private record Flow(EnumSet<State> next, EnumSet<State> exits) {}

    private static EnumSet<State> union(EnumSet<State> first, EnumSet<State> second) {
        var result = first.clone();
        result.addAll(second);
        return result;
    }

    private static EnumSet<State> advance(EnumSet<State> current, EnumSet<State> effects) {
        var result = EnumSet.noneOf(State.class);
        for (var before : current) {
            for (var effect : effects) {
                result.add(before.ordinal() > effect.ordinal() ? before : effect);
            }
        }
        return result;
    }

    private static final class Analyzer {
        private final JavaSource source;
        private final Map<Element, TreePath> localMethods = new HashMap<>();
        private final Set<Tree> active = new HashSet<>();
        private final Map<Tree, EnumSet<State>> helperOutcomes = new HashMap<>();
        private final Set<Element> reassigned = new HashSet<>();

        Analyzer(JavaSource source) {
            this.source = source;
            new TreePathScanner<Void, Void>() {
                @Override public Void visitMethod(MethodTree method, Void unused) {
                    if (method.getBody() != null && source.element(getCurrentPath()) instanceof ExecutableElement member
                            && (member.getModifiers().contains(Modifier.PRIVATE)
                            || member.getModifiers().contains(Modifier.STATIC)
                            || member.getModifiers().contains(Modifier.FINAL))) {
                        localMethods.put(member, getCurrentPath());
                    }
                    return super.visitMethod(method, unused);
                }

                @Override public Void visitAssignment(AssignmentTree assignment, Void unused) {
                    reassigned.add(source.element(new TreePath(getCurrentPath(), assignment.getVariable())));
                    return super.visitAssignment(assignment, unused);
                }
            }.scan(source.unit, null);
        }

        EnumSet<State> method(TreePath method, boolean frameworkException) {
            var body = ((MethodTree) method.getLeaf()).getBody();
            if (!active.add(method.getLeaf())) {
                return EnumSet.of(State.UNKNOWN);
            }
            try {
                var flow = statement(new TreePath(method, body), EnumSet.of(
                        frameworkException ? State.ASSERTED : State.PLAIN));
                return union(flow.next(), flow.exits());
            } finally {
                active.remove(method.getLeaf());
            }
        }

        private Flow statement(TreePath tree, EnumSet<State> input) {
            var empty = EnumSet.noneOf(State.class);
            if (input.isEmpty()) {
                return new Flow(empty, empty);
            }
            var node = tree.getLeaf();
            if (node instanceof BlockTree block) {
                var next = input;
                var exits = empty;
                for (var child : block.getStatements()) {
                    var flow = statement(new TreePath(tree, child), next);
                    next = flow.next();
                    exits = union(exits, flow.exits());
                }
                return new Flow(next, exits);
            }
            if (node instanceof IfTree branch) {
                var tested = expression(tree, branch.getCondition(), input);
                Boolean literal = booleanLiteral(branch.getCondition());
                if (Boolean.TRUE.equals(literal)) {
                    return statement(new TreePath(tree, branch.getThenStatement()), tested);
                }
                var alternate = branch.getElseStatement() == null ? new Flow(tested, empty)
                        : statement(new TreePath(tree, branch.getElseStatement()), tested);
                if (Boolean.FALSE.equals(literal)) {
                    return alternate;
                }
                var consequent = statement(new TreePath(tree, branch.getThenStatement()), tested);
                return new Flow(union(consequent.next(), alternate.next()), union(consequent.exits(), alternate.exits()));
            }
            if (node instanceof ReturnTree exit) {
                return new Flow(empty, expression(tree, exit.getExpression(), input));
            }
            if (node instanceof ThrowTree thrown) {
                var effects = expression(tree, thrown.getExpression(), input);
                return new Flow(empty, advance(effects, EnumSet.of(State.UNKNOWN)));
            }
            if (node instanceof AssertTree check) {
                return new Flow(advance(expression(tree, check.getCondition(), input), EnumSet.of(State.ASSERTED)), empty);
            }
            if (node instanceof ExpressionStatementTree statement) {
                return new Flow(expression(tree, statement.getExpression(), input), empty);
            }
            if (node instanceof VariableTree variable) {
                return new Flow(expression(tree, variable.getInitializer(), input), empty);
            }
            if (node instanceof ClassTree || node.getKind() == Tree.Kind.EMPTY_STATEMENT) {
                return new Flow(input, empty);
            }
            // 循环、异常处理等需要运行证据补全其退出路径。确定的输入调用仍可定位。
            var effect = effects(tree);
            var result = advance(input, EnumSet.of(State.UNKNOWN));
            if (effect.contains(State.INTERACTIVE)) {
                result.add(State.INTERACTIVE);
            }
            return new Flow(result, result);
        }

        private static Boolean booleanLiteral(ExpressionTree condition) {
            while (condition instanceof ParenthesizedTree group) {
                condition = group.getExpression();
            }
            return condition instanceof LiteralTree literal && literal.getValue() instanceof Boolean value ? value : null;
        }

        private EnumSet<State> expression(TreePath parent, ExpressionTree tree, EnumSet<State> input) {
            return tree == null ? input : advance(input, effects(new TreePath(parent, tree)));
        }

        private EnumSet<State> effects(TreePath expression) {
            return orPlain(new TreePathScanner<EnumSet<State>, Void>() {
                @Override public EnumSet<State> reduce(EnumSet<State> first, EnumSet<State> second) {
                    return first == null ? second : second == null ? first : advance(first, second);
                }

                @Override public EnumSet<State> visitConditionalExpression(ConditionalExpressionTree tree, Void unused) {
                    return advance(walk(tree.getCondition()), union(walk(tree.getTrueExpression()), walk(tree.getFalseExpression())));
                }

                @Override public EnumSet<State> visitBinary(BinaryTree tree, Void unused) {
                    if (Set.of(Tree.Kind.CONDITIONAL_AND, Tree.Kind.CONDITIONAL_OR).contains(tree.getKind())) {
                        return advance(walk(tree.getLeftOperand()), union(EnumSet.of(State.PLAIN), walk(tree.getRightOperand())));
                    }
                    return super.visitBinary(tree, unused);
                }

                @Override public EnumSet<State> visitLambdaExpression(LambdaExpressionTree tree, Void unused) {
                    return EnumSet.of(State.PLAIN);
                }

                @Override public EnumSet<State> visitMemberReference(MemberReferenceTree tree, Void unused) {
                    return EnumSet.of(State.PLAIN);
                }

                @Override public EnumSet<State> visitClass(ClassTree tree, Void unused) {
                    return EnumSet.of(State.PLAIN);
                }

                @Override public EnumSet<State> visitMethodInvocation(MethodInvocationTree call, Void unused) {
                    var current = getCurrentPath();
                    var earlier = orPlain(super.visitMethodInvocation(call, unused));
                    if (interactive(current, call)) {
                        return advance(earlier, EnumSet.of(State.INTERACTIVE));
                    }
                    if (recognizedAssertion(current, call)) {
                        // 只有明确执行回调的断言才把 lambda 内的交互读取纳入当前用例。
                        if (Set.of("assertThrows", "assertThrowsExactly", "expectThrows", "assertDoesNotThrow",
                                "assertTimeout", "assertTimeoutPreemptively").contains(methodName(call))) {
                            for (var argument : call.getArguments()) {
                                if (argument instanceof LambdaExpressionTree callback
                                        && effects(new TreePath(new TreePath(current, argument), callback.getBody()))
                                        .contains(State.INTERACTIVE)) {
                                    return advance(earlier, EnumSet.of(State.INTERACTIVE));
                                }
                            }
                        }
                        return advance(earlier, EnumSet.of(State.ASSERTED));
                    }
                    var helper = localMethods.get(source.element(current));
                    if (helper != null && !active.contains(helper.getLeaf())) {
                        var result = helperOutcomes.get(helper.getLeaf());
                        if (result == null) {
                            result = method(helper, false);
                            helperOutcomes.put(helper.getLeaf(), result);
                        }
                        return advance(earlier, result);
                    }
                    String owner = invocationOwner(current, call);
                    if ("java.io.PrintStream".equals(owner) || "java.lang.System".equals(owner)) {
                        return earlier;
                    }
                    return advance(earlier, EnumSet.of(State.UNKNOWN));
                }

                @Override public EnumSet<State> visitNewClass(NewClassTree tree, Void unused) {
                    var args = orPlain(super.visitNewClass(tree, unused));
                    var type = source.type(getCurrentPath());
                    return type != null && type.toString().startsWith("java.") ? args
                            : advance(args, EnumSet.of(State.UNKNOWN));
                }

                private EnumSet<State> walk(Tree node) {
                    return orPlain(scan(node, null));
                }
            }.scan(expression, null));
        }

        private static EnumSet<State> orPlain(EnumSet<State> states) {
            return states == null ? EnumSet.of(State.PLAIN) : states;
        }

        private boolean recognizedAssertion(TreePath current, MethodInvocationTree call) {
            String name = methodName(call);
            String owner = invocationOwner(current, call);
            if (owner != null && ASSERTION_OWNERS.contains(owner) && ASSERTIONS.contains(name)
                    || "org.hamcrest.MatcherAssert".equals(owner) && "assertThat".equals(name)) {
                return true;
            }
            if (call.getMethodSelect() instanceof MemberSelectTree select && select.getExpression() instanceof MethodInvocationTree chained
                    && (name.startsWith("is") || name.startsWith("has") || name.startsWith("contains")
                    || name.startsWith("matches") || name.equals("satisfies"))) {
                var chainedPath = new TreePath(new TreePath(current, select), chained);
                String entry = invocationOwner(chainedPath, chained);
                return entry != null && ASSERT_THAT_OWNERS.contains(entry) && Set.of("assertThat", "then").contains(methodName(chained));
            }
            return false;
        }

        private boolean interactive(TreePath current, MethodInvocationTree call) {
            String name = methodName(call);
            if (!(call.getMethodSelect() instanceof MemberSelectTree select)) {
                return false;
            }
            var receiver = new TreePath(new TreePath(current, select), select.getExpression());
            var type = source.type(receiver);
            if (type != null && "java.io.Console".equals(type.toString())) {
                return name.startsWith("read");
            }
            return type != null && INPUT_TYPES.contains(type.toString())
                    && (name.startsWith("read") || name.startsWith("next") || name.startsWith("hasNext"))
                    && readsStandardInput(receiver, new HashSet<>());
        }

        private boolean readsStandardInput(TreePath tree, Set<Element> examined) {
            var element = source.element(tree);
            if (element != null && element.getSimpleName().contentEquals("in")
                    && element.getEnclosingElement().toString().equals("java.lang.System")) {
                return true;
            }
            if (tree.getLeaf() instanceof NewClassTree created) {
                return created.getArguments().stream().anyMatch(arg -> readsStandardInput(new TreePath(tree, arg), examined));
            }
            if (tree.getLeaf() instanceof ParenthesizedTree group) {
                return readsStandardInput(new TreePath(tree, group.getExpression()), examined);
            }
            var declaration = element == null ? null : source.declaration(element);
            return element != null && examined.add(element) && declaration != null
                    && declaration.getCompilationUnit().equals(source.unit)
                    && declaration.getLeaf() instanceof VariableTree variable && variable.getInitializer() != null
                    && source.positions.getStartPosition(source.unit, variable)
                    < source.positions.getStartPosition(source.unit, tree.getLeaf())
                    && (element.getModifiers().contains(Modifier.FINAL)
                    || element.getKind() == ElementKind.LOCAL_VARIABLE && !reassigned.contains(element))
                    && readsStandardInput(new TreePath(declaration, variable.getInitializer()), examined);
        }

        private String invocationOwner(TreePath current, MethodInvocationTree call) {
            if (source.element(current) instanceof ExecutableElement executable
                    && executable.getEnclosingElement() instanceof TypeElement type && type.asType().getKind() != TypeKind.ERROR) {
                return type.getQualifiedName().toString();
            }
            var imports = source.unit.getImports().stream().map(ImportTree::getQualifiedIdentifier).map(Object::toString).toList();
            if (call.getMethodSelect() instanceof MemberSelectTree select) {
                String receiver = select.getExpression().toString();
                if (receiver.contains(".")) {
                    return receiver;
                }
                return unique(imports.stream().filter(i -> i.endsWith("." + receiver)).toList());
            }
            String method = methodName(call);
            var owners = new LinkedHashSet<String>();
            for (var imported : source.unit.getImports()) {
                if (imported.isStatic()) {
                    String value = imported.getQualifiedIdentifier().toString();
                    if (value.endsWith("." + method) || value.endsWith(".*")) {
                        owners.add(value.substring(0, value.lastIndexOf('.')));
                    }
                }
            }
            return unique(List.copyOf(owners));
        }

        private static String unique(List<String> choices) {
            return choices.size() == 1 ? choices.get(0) : null;
        }

        private static String methodName(MethodInvocationTree call) {
            return call.getMethodSelect() instanceof MemberSelectTree select ? select.getIdentifier().toString()
                    : call.getMethodSelect().toString();
        }
    }
}
