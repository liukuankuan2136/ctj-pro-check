package com.procheck.engine;

import com.procheck.engine.JavaRules.AttributedDetector;
import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.AssignmentTree;
import com.sun.source.tree.ClassTree;
import com.sun.source.tree.CompoundAssignmentTree;
import com.sun.source.tree.EnhancedForLoopTree;
import com.sun.source.tree.IdentifierTree;
import com.sun.source.tree.LambdaExpressionTree;
import com.sun.source.tree.MemberSelectTree;
import com.sun.source.tree.MethodInvocationTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.UnaryTree;
import com.sun.source.util.TreePath;
import com.sun.source.util.TreePathScanner;
import javax.lang.model.element.Element;
import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.TypeElement;
import javax.lang.model.element.VariableElement;
import javax.lang.model.type.TypeKind;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/** 通过真实变量和调用符号核对 keySet 循环中的同键二次查询。 */
final class JavaMapIteration extends AttributedDetector {
    private static final Set<String> MUTATIONS = Set.of("clear", "put", "putAll", "putIfAbsent", "remove",
            "replace", "replaceAll", "compute", "computeIfAbsent", "computeIfPresent", "merge");

    @Override public String id() { return "java.map-entry-iteration"; }
    @Override String coverageGap() { return "Map 或键的符号无法解析，或循环中可能改变对应关系"; }

    @Override Check check(Input input, JavaSource source, String revision, String path) {
        var result = new Check();
        new Symbols(source) {
            @Override public Void visitEnhancedForLoop(EnhancedForLoopTree loop, Void unused) {
                if (loop.getExpression() instanceof MethodInvocationTree keys
                        && keys.getMethodSelect() instanceof MemberSelectTree member
                        && member.getIdentifier().contentEquals("keySet") && keys.getArguments().isEmpty()) {
                    var expression = new TreePath(getCurrentPath(), keys);
                    var selection = new TreePath(expression, member);
                    var receiver = directReceiver(source, new TreePath(selection, member.getExpression()));
                    var key = source.element(new TreePath(getCurrentPath(), loop.getVariable()));
                    if (uncertain(source, selection)) {
                        result.unknown = true;
                    } else if (standardMapMethod(source, selection)) {
                        if (receiver == null || key == null) {
                            result.unknown = true;
                        } else {
                            inspect(loop, keys, receiver, key);
                        }
                    }
                }
                return super.visitEnhancedForLoop(loop, unused);
            }

            private void inspect(EnhancedForLoopTree loop, MethodInvocationTree keys, VariableElement map, Element key) {
                var body = new LoopBody(source, map, key);
                body.scan(new TreePath(getCurrentPath(), loop.getStatement()), null);
                if (body.uncertain || !body.lookups.isEmpty() && body.mutated) {
                    result.unknown = true;
                    return;
                }
                if (body.lookups.isEmpty()) {
                    return;
                }
                String context = symbol();
                String name = map.getSimpleName().toString();
                var lookup = body.lookups.get(0);
                var location = Review.evidence(revision, path, source.text, source.start(lookup), source.end(lookup), context);
                var loopKey = Review.evidence(revision, path, source.text, source.start(keys), source.end(keys), context);
                result.hits.add(new Hit("map-entry-iteration:" + context + ":" + name + ":" + key.getSimpleName(),
                        "遍历 Map 键时重复查询关联值", "同一 Map 的 keySet 循环使用当前键再次调用 get。",
                        "同时使用键和值时遍历 entrySet，保留适用的 Map 语义。",
                        List.of(location, loopKey), List.of(location), null, null, Map.of()));
            }
        }.scan(source.unit, null);
        return result;
    }

    private static final class LoopBody extends TreePathScanner<Void, Void> {
        final JavaSource source;
        final VariableElement map;
        final Element key;
        final List<MethodInvocationTree> lookups = new ArrayList<>();
        boolean mutated;
        boolean uncertain;

        LoopBody(JavaSource source, VariableElement map, Element key) {
            this.source = source;
            this.map = map;
            this.key = key;
        }

        @Override public Void visitMethodInvocation(MethodInvocationTree call, Void unused) {
            if (call.getMethodSelect() instanceof MemberSelectTree member) {
                var selection = new TreePath(getCurrentPath(), member);
                var receiver = directReceiver(source, new TreePath(selection, member.getExpression()));
                if (map.equals(receiver)) {
                    String operation = member.getIdentifier().toString();
                    mutated |= MUTATIONS.contains(operation);
                    if (operation.equals("get") && call.getArguments().size() == 1
                            && Objects.equals(key, source.element(new TreePath(getCurrentPath(), call.getArguments().get(0))))) {
                        if (standardMapMethod(source, selection)) {
                            lookups.add(call);
                        } else if (uncertain(source, selection)) {
                            uncertain = true;
                        }
                    }
                }
            }
            return super.visitMethodInvocation(call, unused);
        }

        @Override public Void visitAssignment(AssignmentTree assignment, Void unused) {
            changed(assignment.getVariable());
            return super.visitAssignment(assignment, unused);
        }

        @Override public Void visitCompoundAssignment(CompoundAssignmentTree assignment, Void unused) {
            changed(assignment.getVariable());
            return super.visitCompoundAssignment(assignment, unused);
        }

        @Override public Void visitUnary(UnaryTree operation, Void unused) {
            switch (operation.getKind()) {
                case PREFIX_INCREMENT, PREFIX_DECREMENT, POSTFIX_INCREMENT, POSTFIX_DECREMENT ->
                        changed(operation.getExpression());
                default -> { }
            }
            return super.visitUnary(operation, unused);
        }

        @Override public Void visitLambdaExpression(LambdaExpressionTree lambda, Void unused) { return null; }
        @Override public Void visitClass(ClassTree declaration, Void unused) { return null; }

        private void changed(Tree target) {
            var element = source.element(new TreePath(getCurrentPath(), target));
            mutated |= map.equals(element) || key.equals(element);
        }
    }

    private static VariableElement directReceiver(JavaSource source, TreePath receiver) {
        Tree tree = receiver.getLeaf();
        boolean direct = tree instanceof IdentifierTree || tree instanceof MemberSelectTree selected
                && selected.getExpression() instanceof IdentifierTree qualifier && qualifier.getName().contentEquals("this");
        return direct && source.element(receiver) instanceof VariableElement variable ? variable : null;
    }

    private static boolean standardMapMethod(JavaSource source, TreePath selection) {
        if (!(source.element(selection) instanceof ExecutableElement method)
                || !(method.getEnclosingElement() instanceof TypeElement owner) || uncertain(source, selection)) {
            return false;
        }
        var module = source.elements.getModuleOf(owner);
        var map = source.elements.getTypeElement("java.util.Map");
        return module != null && module.getQualifiedName().contentEquals("java.base")
                && source.types.isSubtype(source.types.erasure(owner.asType()), source.types.erasure(map.asType()));
    }

    private static boolean uncertain(JavaSource source, TreePath selection) {
        var type = source.type(selection);
        return type == null || type.getKind() == TypeKind.ERROR;
    }
}
