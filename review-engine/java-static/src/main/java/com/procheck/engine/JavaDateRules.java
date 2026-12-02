package com.procheck.engine;

import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.JavaDetector;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.IdentifierTree;
import com.sun.source.tree.ImportTree;
import com.sun.source.tree.MemberSelectTree;
import com.sun.source.tree.MethodInvocationTree;
import com.sun.source.tree.NewClassTree;
import com.sun.source.tree.ParenthesizedTree;
import com.sun.source.tree.Tree;
import com.sun.source.util.TreePath;

import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.Modifier;
import javax.lang.model.element.TypeElement;
import javax.lang.model.type.DeclaredType;
import javax.lang.model.type.TypeKind;
import javax.lang.model.type.TypeMirror;
import java.util.Set;

final class JavaDateRules {
    private static final Set<String> JDBC_TYPES = Set.of("java.sql.Date", "java.sql.Time", "java.sql.Timestamp");
    private static final Set<String> DATE_NAMES = Set.of("Date", "Time", "Timestamp");

    private JavaDateRules() {}

    static final class CurrentMillis extends JavaDetector {
        @Override public String id() { return "java.date-current-millis"; }
        @Override boolean requiresSymbols() { return true; }
        @Override String coverageGap() { return "无法解析无参 Date 构造器对应的类型"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            new Symbols(source) {
                @Override public Void visitMethodInvocation(MethodInvocationTree invocation, Void unused) {
                    if (invocation.getMethodSelect() instanceof MemberSelectTree method
                            && method.getIdentifier().contentEquals("getTime") && invocation.getArguments().isEmpty()) {
                        var receiver = receiver(getCurrentPath(), method);
                        if (receiver.getLeaf() instanceof NewClassTree constructor && constructor.getArguments().isEmpty()
                                && constructor.getClassBody() == null) {
                            TypeMirror type = source.type(receiver);
                            if (type instanceof DeclaredType declared && declared.asElement() instanceof TypeElement element
                                    && type.getKind() != TypeKind.ERROR && element.getQualifiedName().contentEquals("java.util.Date")) {
                                result.hits.add(new Hit("date-millis:" + symbol(), "直接构造 Date 读取当前毫秒",
                                        "无参 java.util.Date 构造后直接读取 getTime() 只是取得当前毫秒。",
                                        "使用 System.currentTimeMillis() 直接读取当前毫秒。",
                                        Review.evidence(revision, path, source.text, source.start(invocation),
                                                source.end(invocation), symbol())));
                            } else if (unresolved(type) && simpleName(constructor.getIdentifier()).equals("Date")) {
                                result.unknown = true;
                            }
                        }
                    }
                    return super.visitMethodInvocation(invocation, unused);
                }
            }.scan(source.unit, null);
            return result;
        }
    }

    static final class JdbcDateTypes extends JavaDetector {
        @Override public String id() { return "java.jdbc-legacy-date"; }
        @Override boolean requiresSymbols() { return true; }
        @Override String coverageGap() { return "无法确认日期类型或静态调用是否属于 java.sql 日期 API"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            boolean knownStaticImport = source.unit.getImports().stream().filter(ImportTree::isStatic)
                    .map(item -> item.getQualifiedIdentifier().toString())
                    .anyMatch(name -> JDBC_TYPES.stream().anyMatch(owner -> name.startsWith(owner + ".")));
            new Symbols(source) {
                @Override public Void visitImport(ImportTree imported, Void unused) {
                    return null;
                }

                @Override public Void visitIdentifier(IdentifierTree tree, Void unused) {
                    inspectType(tree, tree.getName().toString());
                    return super.visitIdentifier(tree, unused);
                }

                @Override public Void visitMemberSelect(MemberSelectTree tree, Void unused) {
                    inspectType(tree, tree.getIdentifier().toString());
                    return super.visitMemberSelect(tree, unused);
                }

                @Override public Void visitMethodInvocation(MethodInvocationTree invocation, Void unused) {
                    if (invocation.getMethodSelect() instanceof IdentifierTree method) {
                        var element = source.element(new TreePath(getCurrentPath(), method));
                        if (element instanceof ExecutableElement executable && executable.getModifiers().contains(Modifier.STATIC)
                                && executable.getEnclosingElement() instanceof TypeElement owner
                                && JDBC_TYPES.contains(owner.getQualifiedName().toString())) {
                            report(method, owner.getQualifiedName().toString());
                        } else if (knownStaticImport && element == null) {
                            result.unknown = true;
                        }
                    }
                    return super.visitMethodInvocation(invocation, unused);
                }

                private void inspectType(Tree node, String simple) {
                    if (!DATE_NAMES.contains(simple)) {
                        return;
                    }
                    var pathToNode = getCurrentPath();
                    var element = source.element(pathToNode);
                    if (element instanceof TypeElement type && JDBC_TYPES.contains(type.getQualifiedName().toString())
                            && !unresolved(source.type(pathToNode))) {
                        report(node, type.getQualifiedName().toString());
                    } else if (unresolved(source.type(pathToNode))) {
                        result.unknown = true;
                    }
                }

                private void report(Tree node, String type) {
                    result.hits.add(new Hit("jdbc-date:" + symbol() + ":" + type, "使用受限的 JDBC 日期类型",
                            "源码引用 " + type + "。", "按日期、时间或时间点语义选择 java.time 类型，并核对映射契约。",
                            Review.evidence(revision, path, source.text, source.start(node), source.end(node), symbol())));
                }
            }.scan(source.unit, null);
            return result;
        }
    }

    private static TreePath receiver(TreePath invocation, MemberSelectTree method) {
        var path = new TreePath(new TreePath(invocation, method), method.getExpression());
        while (path.getLeaf() instanceof ParenthesizedTree parentheses) {
            path = new TreePath(path, parentheses.getExpression());
        }
        return path;
    }

    private static boolean unresolved(TypeMirror type) {
        return type == null || type.getKind() == TypeKind.ERROR;
    }

    private static String simpleName(Tree tree) {
        if (tree instanceof IdentifierTree identifier) {
            return identifier.getName().toString();
        }
        if (tree instanceof MemberSelectTree member) {
            return member.getIdentifier().toString();
        }
        return "";
    }
}
