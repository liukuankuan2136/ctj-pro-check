package com.procheck.engine;

import com.procheck.engine.JavaRules.AttributedDetector;
import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.MemberReferenceTree;
import com.sun.source.tree.MemberSelectTree;
import com.sun.source.tree.MethodInvocationTree;
import com.sun.source.tree.NewClassTree;
import com.sun.source.tree.ParenthesizedTree;
import com.sun.source.tree.Tree;
import com.sun.source.util.TreePath;

import javax.lang.model.element.Element;
import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.TypeElement;
import javax.lang.model.element.VariableElement;
import javax.lang.model.type.TypeKind;
import java.util.List;
import java.util.Set;

final class JavaLoggingRules {
    private JavaLoggingRules() {}

    abstract static class ProductionDetector extends AttributedDetector {
        @Override boolean applicableSource(Input input, String path) {
            List<?> excluded = (List<?>) input.parameters().getOrDefault("sourceExceptions", List.of());
            if (excluded.contains(path)) {
                return false;
            }
            List<?> roots = (List<?>) input.parameters().getOrDefault("productionSourcePaths", List.of());
            return roots.isEmpty()
                    ? ("/" + path).contains("/src/main/java/")
                    : roots.stream().anyMatch(root -> path.startsWith(root + "/"));
        }

        @Override String sourceScopeGap() { return "文件位于生产源码范围之外，或已登记为命令行或适配层例外"; }
    }

    static final class DirectConsole extends ProductionDetector {
        private static final Set<String> WRITES = Set.of("print", "println", "printf", "format", "write", "append");

        @Override public String id() { return "java.direct-console-log"; }
        @Override String coverageGap() { return "无法确定标准流或堆栈打印调用所绑定的符号"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            new Symbols(source) {
                @Override public Void visitMethodInvocation(MethodInvocationTree tree, Void unused) {
                    var select = new TreePath(getCurrentPath(), tree.getMethodSelect());
                    String name = simpleName(tree.getMethodSelect());
                    if (name.equals("printStackTrace")) {
                        inspectStackTrace(tree, select);
                    } else if (WRITES.contains(name) && tree.getMethodSelect() instanceof MemberSelectTree member) {
                        inspectStream(tree, new TreePath(select, member.getExpression()));
                    }
                    return super.visitMethodInvocation(tree, unused);
                }

                @Override public Void visitMemberReference(MemberReferenceTree tree, Void unused) {
                    String name = tree.getName().toString();
                    if (name.equals("printStackTrace")) {
                        inspectStackTrace(tree, getCurrentPath());
                    } else if (WRITES.contains(name)) {
                        inspectStream(tree, new TreePath(getCurrentPath(), tree.getQualifierExpression()));
                    }
                    return super.visitMemberReference(tree, unused);
                }

                private void inspectStackTrace(Tree operation, TreePath select) {
                    var method = source.element(select);
                    if (method instanceof ExecutableElement && owner(method).equals("java.lang.Throwable")) {
                        report(operation, "Throwable.printStackTrace");
                    } else if (unresolved(source, select)) {
                        result.unknown = true;
                    }
                }

                private void inspectStream(Tree operation, TreePath candidate) {
                    TreePath receiver = candidate;
                    while (receiver.getLeaf() instanceof ParenthesizedTree enclosing) {
                        receiver = new TreePath(receiver, enclosing.getExpression());
                    }
                    var field = source.element(receiver);
                    String name = simpleName(receiver.getLeaf());
                    if (!name.equals("out") && !name.equals("err")) {
                        return;
                    }
                    if (field instanceof VariableElement && owner(field).equals("java.lang.System")) {
                        report(operation, "System." + name);
                    } else if (unresolved(source, receiver)) {
                        result.unknown = true;
                    }
                }

                private void report(Tree operation, String target) {
                    result.hits.add(new Hit("direct-console:" + symbol() + ":" + target,
                            "生产代码直接输出日志或异常堆栈", "源码直接使用 " + target + "。",
                            "使用项目日志门面记录必要上下文和异常因果信息。",
                            Review.evidence(revision, path, source.text, source.start(operation), source.end(operation), symbol())));
                }
            }.scan(source.unit, null);
            return result;
        }
    }

    static final class LoggingBackend extends ProductionDetector {
        private static final Set<String> BACKENDS = Set.of("ch.qos.logback.", "org.apache.log4j.", "org.apache.logging.log4j.");
        private static final Set<String> CANDIDATE_METHODS = Set.of("getLogger", "trace", "debug", "info", "warn",
                "error", "fatal", "log", "getContext", "addAppender");

        @Override public String id() { return "java.logging-backend-api"; }
        @Override String coverageGap() { return "日志实现的类型或调用无法在固定源码上下文解析"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            boolean backendImported = source.unit.getImports().stream()
                    .anyMatch(imported -> backend(imported.getQualifiedIdentifier().toString()));
            new Symbols(source) {
                @Override public Void visitMethodInvocation(MethodInvocationTree tree, Void unused) {
                    var select = new TreePath(getCurrentPath(), tree.getMethodSelect());
                    boolean candidate = backendImported && CANDIDATE_METHODS.contains(simpleName(tree.getMethodSelect()))
                            || backend(tree.getMethodSelect().toString());
                    examine(tree, select, candidate);
                    return super.visitMethodInvocation(tree, unused);
                }

                @Override public Void visitNewClass(NewClassTree tree, Void unused) {
                    examine(tree, getCurrentPath(), backendImported || backend(tree.getIdentifier().toString()));
                    return super.visitNewClass(tree, unused);
                }

                @Override public Void visitMemberReference(MemberReferenceTree tree, Void unused) {
                    boolean candidate = backendImported || backend(tree.getQualifierExpression().toString());
                    examine(tree, getCurrentPath(), candidate);
                    return super.visitMemberReference(tree, unused);
                }

                private void examine(Tree operation, TreePath selection, boolean candidate) {
                    var element = source.element(selection);
                    String qualified = owner(element);
                    if (element instanceof ExecutableElement && !unresolved(source, selection) && backend(qualified)) {
                        result.hits.add(new Hit("log-backend:" + symbol() + ":" + qualified + ":" + element.getSimpleName(),
                                "业务源码直接依赖日志实现 API", "调用由 " + qualified + " 声明。",
                                "将业务调用改为已登记的日志门面，保留实现配置在适配层。",
                                Review.evidence(revision, path, source.text, source.start(operation), source.end(operation), symbol())));
                    } else if (candidate && unresolved(source, selection)) {
                        result.unknown = true;
                    }
                }
            }.scan(source.unit, null);
            return result;
        }

        private static boolean backend(String name) {
            return BACKENDS.stream().anyMatch(name::startsWith);
        }
    }

    private static String owner(Element element) {
        return element != null && element.getEnclosingElement() instanceof TypeElement type
                ? type.getQualifiedName().toString() : "";
    }

    private static String simpleName(Tree expression) {
        return expression instanceof MemberSelectTree member ? member.getIdentifier().toString() : expression.toString();
    }

    private static boolean unresolved(JavaSource source, TreePath path) {
        var type = source.type(path);
        return type == null || type.getKind() == TypeKind.ERROR;
    }
}
