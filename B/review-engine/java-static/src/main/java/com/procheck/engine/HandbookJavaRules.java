package com.procheck.engine;

import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.JavaDetector;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Evidence;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.AnnotatedTypeTree;
import com.sun.source.tree.ClassTree;
import com.sun.source.tree.DoWhileLoopTree;
import com.sun.source.tree.EnhancedForLoopTree;
import com.sun.source.tree.ExpressionTree;
import com.sun.source.tree.ForLoopTree;
import com.sun.source.tree.IfTree;
import com.sun.source.tree.LambdaExpressionTree;
import com.sun.source.tree.MemberSelectTree;
import com.sun.source.tree.MethodInvocationTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.tree.NewClassTree;
import com.sun.source.tree.ReturnTree;
import com.sun.source.tree.StatementTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.TryTree;
import com.sun.source.tree.WhileLoopTree;
import com.sun.source.util.TreePath;

import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.TypeElement;
import javax.lang.model.type.TypeKind;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Supplier;

final class HandbookJavaRules {
    private static final String BIG_DECIMAL = "java.math.BigDecimal";
    private static final String EXECUTORS = "java.util.concurrent.Executors";

    private HandbookJavaRules() { }

    static final class ControlBracesDetector extends JavaDetector {
        @Override
        public String id() { return "java.control-braces"; }

        @Override
        Check check(Input input, JavaSource source, String revision, String path) {
            Check result = new Check();
            new Symbols(source) {
                @Override
                public Void visitIf(IfTree tree, Void unused) {
                    String condition = tree.getCondition().toString();
                    checkBody("if", condition, source.start(tree), tree.getThenStatement());
                    StatementTree otherwise = tree.getElseStatement();
                    // A direct else-if is a continuation. Its branches are visited independently.
                    if (otherwise != null && otherwise.getKind() != Tree.Kind.IF) {
                        checkBody("else", condition, source.start(otherwise), otherwise);
                    }
                    return super.visitIf(tree, unused);
                }

                @Override
                public Void visitForLoop(ForLoopTree tree, Void unused) {
                    String header = tree.getInitializer() + ";" + tree.getCondition() + ";" + tree.getUpdate();
                    checkBody("for", header, source.start(tree), tree.getStatement());
                    return super.visitForLoop(tree, unused);
                }

                @Override
                public Void visitEnhancedForLoop(EnhancedForLoopTree tree, Void unused) {
                    String header = tree.getVariable() + ":" + tree.getExpression();
                    checkBody("增强 for", header, source.start(tree), tree.getStatement());
                    return super.visitEnhancedForLoop(tree, unused);
                }

                @Override
                public Void visitWhileLoop(WhileLoopTree tree, Void unused) {
                    checkBody("while", tree.getCondition().toString(), source.start(tree), tree.getStatement());
                    return super.visitWhileLoop(tree, unused);
                }

                @Override
                public Void visitDoWhileLoop(DoWhileLoopTree tree, Void unused) {
                    checkBody("do", tree.getCondition().toString(), source.start(tree), tree.getStatement());
                    return super.visitDoWhileLoop(tree, unused);
                }

                private void checkBody(String control, String header, int line, StatementTree body) {
                    if (body.getKind() == Tree.Kind.BLOCK) {
                        return;
                    }
                    Evidence position = Review.evidence(revision, path, source.text, line, source.start(body), symbol());
                    result.hits.add(new Hit(symbol() + ":control:" + control + ":" + header, "控制语句体缺少花括号",
                            control + " 的语句体未使用块结构。", "用花括号包住对应分支或循环体后复扫。", position));
                }
            }.scan(source.unit, null);
            return result;
        }
    }

    static final class BigDecimalConstructorDetector extends JavaDetector {
        @Override
        public String id() { return "java.big-decimal-constructor"; }

        @Override
        boolean requiresSymbols() { return true; }

        @Override
        String coverageGap() { return "无法从固定 Java 源码和当前 JDK 确认 BigDecimal 类型、参数类型或构造器重载"; }

        @Override
        Check check(Input input, JavaSource source, String revision, String path) {
            Check result = new Check();
            new Symbols(source) {
                @Override
                public Void visitNewClass(NewClassTree tree, Void unused) {
                    ExpressionTree identifier = tree.getIdentifier();
                    String target = identifier instanceof AnnotatedTypeTree annotated
                            ? annotated.getUnderlyingType().toString() : identifier.toString();
                    if (!target.equals("BigDecimal") && !target.endsWith(".BigDecimal")) {
                        return super.visitNewClass(tree, unused);
                    }
                    TreePath classPath = new TreePath(getCurrentPath(), identifier);
                    var type = source.type(classPath);
                    if (type == null || type.getKind() == TypeKind.ERROR) {
                        result.unknown = true;
                    } else if (BIG_DECIMAL.equals(type.toString())) {
                        checkConstructor(tree);
                    }
                    return super.visitNewClass(tree, unused);
                }

                private void checkConstructor(NewClassTree tree) {
                    if (!(source.element(getCurrentPath()) instanceof ExecutableElement constructor)
                            || !argumentsKnown(source, getCurrentPath(), tree.getArguments())
                            || constructor.getParameters().isEmpty()) {
                        result.unknown = true;
                        return;
                    }
                    if (constructor.getParameters().get(0).asType().getKind() != TypeKind.DOUBLE) {
                        return;
                    }
                    Evidence position = Review.evidence(revision, path, source.text,
                            source.start(tree), source.end(tree), symbol());
                    result.hits.add(new Hit(symbol() + ":BigDecimal(double)", "使用 double 构造 BigDecimal",
                            "该调用解析到首参数为 double 的 java.math.BigDecimal 构造器。",
                            "使用精确的字符串构造，或按精度要求使用 BigDecimal.valueOf，再复扫。", position));
                }
            }.scan(source.unit, null);
            return result;
        }
    }

    static final class ExecutorsFactoryDetector extends JavaDetector {
        private static final Set<String> FACTORIES = Set.of("newFixedThreadPool", "newWorkStealingPool",
                "newSingleThreadExecutor", "newCachedThreadPool", "newSingleThreadScheduledExecutor",
                "newScheduledThreadPool", "newThreadPerTaskExecutor", "newVirtualThreadPerTaskExecutor");

        @Override
        public String id() { return "java.executors-factory"; }

        @Override
        boolean requiresSymbols() { return true; }

        @Override
        String coverageGap() { return "无法从固定 Java 源码和当前 JDK 确认线程池工厂调用的归属或重载"; }

        @Override
        Check check(Input input, JavaSource source, String revision, String path) {
            Check result = new Check();
            new Symbols(source) {
                @Override
                public Void visitMethodInvocation(MethodInvocationTree tree, Void unused) {
                    ExpressionTree select = tree.getMethodSelect();
                    String name = select instanceof MemberSelectTree member ? member.getIdentifier().toString() : select.toString();
                    if (!FACTORIES.contains(name)) {
                        return super.visitMethodInvocation(tree, unused);
                    }
                    var element = source.element(getCurrentPath());
                    if (!(element instanceof ExecutableElement method)
                            || !(method.getEnclosingElement() instanceof TypeElement owner)
                            || owner.asType().getKind() == TypeKind.ERROR) {
                        result.unknown = true;
                    } else if (owner.getQualifiedName().contentEquals(EXECUTORS)) {
                        if (argumentsKnown(source, getCurrentPath(), tree.getArguments())) {
                            report(tree, name);
                        } else {
                            result.unknown = true;
                        }
                    }
                    return super.visitMethodInvocation(tree, unused);
                }

                private void report(MethodInvocationTree tree, String name) {
                    Evidence position = Review.evidence(revision, path, source.text,
                            source.start(tree), source.end(tree), symbol());
                    result.hits.add(new Hit(symbol() + ":Executors:" + name, "由 Executors 工厂创建线程池",
                            "调用已解析到 java.util.concurrent.Executors." + name + "。",
                            "改用参数明确的线程池，并结合负载验证容量和拒绝策略。", position));
                }
            }.scan(source.unit, null);
            return result;
        }
    }

    static final class FinallyReturnDetector extends JavaDetector {
        @Override
        public String id() { return "java.finally-return"; }

        @Override
        Check check(Input input, JavaSource source, String revision, String path) {
            Check result = new Check();
            new Symbols(source) {
                private TryTree enclosingFinally;

                @Override
                public Void visitClass(ClassTree tree, Void unused) {
                    return scanIndependent(() -> super.visitClass(tree, unused));
                }

                @Override
                public Void visitMethod(MethodTree tree, Void unused) {
                    return scanIndependent(() -> super.visitMethod(tree, unused));
                }

                @Override
                public Void visitLambdaExpression(LambdaExpressionTree tree, Void unused) {
                    names.addLast("lambda");
                    try {
                        return scanIndependent(() -> super.visitLambdaExpression(tree, unused));
                    } finally {
                        names.removeLast();
                    }
                }

                @Override
                public Void visitTry(TryTree tree, Void unused) {
                    scan(tree.getResources(), unused);
                    scan(tree.getBlock(), unused);
                    scan(tree.getCatches(), unused);
                    if (tree.getFinallyBlock() != null) {
                        TryTree previous = enclosingFinally;
                        enclosingFinally = tree;
                        try {
                            scan(tree.getFinallyBlock(), unused);
                        } finally {
                            enclosingFinally = previous;
                        }
                    }
                    return null;
                }

                @Override
                public Void visitReturn(ReturnTree tree, Void unused) {
                    if (enclosingFinally != null) {
                        Evidence position = Review.evidence(revision, path, source.text,
                                source.start(tree), source.end(tree), symbol());
                        int line = source.start(enclosingFinally.getFinallyBlock());
                        Evidence block = Review.evidence(revision, path, source.text, line, line, symbol());
                        result.hits.add(new Hit(symbol() + ":finally-return", "在 finally 中返回",
                                "该 return 会覆盖当前作用域先前的返回或异常传播。",
                                "在 finally 中只执行清理，将返回置于正常控制流后复扫。",
                                List.of(position, block), position.startLine().equals(block.startLine())
                                        ? List.of(position) : List.of(position, block), null, null, Map.of()));
                    }
                    return super.visitReturn(tree, unused);
                }

                private Void scanIndependent(Supplier<Void> scan) {
                    TryTree previous = enclosingFinally;
                    enclosingFinally = null;
                    try {
                        return scan.get();
                    } finally {
                        enclosingFinally = previous;
                    }
                }
            }.scan(source.unit, null);
            return result;
        }
    }

    private static boolean argumentsKnown(JavaSource source, TreePath invocation,
                                          List<? extends ExpressionTree> arguments) {
        return arguments.stream().allMatch(argument -> {
            var type = source.type(new TreePath(invocation, argument));
            return type != null && type.getKind() != TypeKind.ERROR && type.getKind() != TypeKind.NONE;
        });
    }
}
