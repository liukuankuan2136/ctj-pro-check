package com.procheck.engine;

import com.procheck.engine.JavaRules.AttributedDetector;
import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.NewClassTree;
import com.sun.source.tree.ParameterizedTypeTree;
import com.sun.source.tree.ParenthesizedTree;
import com.sun.source.tree.VariableTree;
import com.sun.source.util.TreePath;
import javax.lang.model.element.Element;
import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.TypeElement;
import javax.lang.model.type.DeclaredType;
import javax.lang.model.type.TypeKind;
import javax.lang.model.type.TypeMirror;
import javax.lang.model.type.TypeVariable;
import java.util.ArrayDeque;
import java.util.HashSet;
import java.util.Set;

/** 验证赋值目标已经唯一约束集合构造器的类泛型实参。 */
final class JavaCollectionDiamond extends AttributedDetector {
    @Override public String id() { return "java.collection-diamond"; }
    @Override String coverageGap() { return "集合构造器类型、赋值目标或 Java 语言级别无法确定"; }

    @Override Check check(Input input, JavaSource source, String revision, String path) {
        var result = new Check();
        String release = input.parameters().getOrDefault("targetJavaFeature", "17").toString();
        boolean diamondAvailable = release.matches("[0-9]{1,4}") && Integer.parseInt(release) >= 7;
        new Symbols(source) {
            @Override public Void visitVariable(VariableTree variable, Void unused) {
                if (variable.getInitializer() != null && variable.getType() != null
                        && source.positions.getEndPosition(source.unit, variable.getType()) >= 0) {
                    var initializer = new TreePath(getCurrentPath(), variable.getInitializer());
                    while (initializer.getLeaf() instanceof ParenthesizedTree parentheses) {
                        initializer = new TreePath(initializer, parentheses.getExpression());
                    }
                    if (initializer.getLeaf() instanceof NewClassTree creation
                            && creation.getIdentifier() instanceof ParameterizedTypeTree explicit
                            && !explicit.getTypeArguments().isEmpty() && creation.getTypeArguments().isEmpty()
                            && creation.getClassBody() == null) {
                        inspect(variable, initializer, explicit);
                    }
                }
                return super.visitVariable(variable, unused);
            }

            private void inspect(VariableTree variable, TreePath initializer, ParameterizedTypeTree explicit) {
                var target = source.type(new TreePath(getCurrentPath(), variable.getType()));
                var current = source.type(initializer);
                if (!diamondAvailable || unknown(target) || unknown(current)) {
                    result.unknown = true;
                    return;
                }
                if (!(target instanceof DeclaredType declaredTarget) || !(current instanceof DeclaredType currentType)
                        || declaredTarget.getTypeArguments().isEmpty()
                        || declaredTarget.getTypeArguments().stream().anyMatch(JavaCollectionDiamond::notFixed)
                        || !(currentType.asElement() instanceof TypeElement constructed)
                        || !(constructed.asType() instanceof DeclaredType formal)
                        || !(source.element(initializer) instanceof ExecutableElement constructor)
                        || !constructor.getTypeParameters().isEmpty()
                        || !standardCollection(source, constructed)
                        || !parametersFixedBy(source, formal, declaredTarget, currentType)) {
                    return;
                }
                String name = variable.getName().toString();
                String typeName = constructed.getQualifiedName().toString();
                result.hits.add(new Hit("collection-diamond:" + symbol() + ":" + name + ":" + typeName,
                        "集合构造器重复填写可推断的类型参数",
                        "变量声明已经唯一约束 " + typeName + " 的泛型实参。",
                        "使用集合构造器的菱形语法 <>，保留原有变量类型和构造参数。",
                        Review.evidence(revision, path, source.text, source.start(explicit), source.end(explicit), symbol())));
            }
        }.scan(source.unit, null);
        return result;
    }

    private static boolean standardCollection(JavaSource source, TypeElement type) {
        var module = source.elements.getModuleOf(type);
        if (module == null || !module.getQualifiedName().contentEquals("java.base")) {
            return false;
        }
        var erased = source.types.erasure(type.asType());
        return Set.of("java.util.Collection", "java.util.Map").stream()
                .map(source.elements::getTypeElement).anyMatch(collection ->
                        source.types.isSubtype(erased, source.types.erasure(collection.asType())));
    }

    private static boolean parametersFixedBy(JavaSource source, DeclaredType formal, DeclaredType target,
                                             DeclaredType constructed) {
        var targetFormal = projection(source, formal, target.asElement());
        var targetActual = projection(source, constructed, target.asElement());
        if (targetFormal == null || targetActual == null || !source.types.isSameType(targetActual, target)) {
            return false;
        }
        var fixed = new HashSet<Element>();
        for (var argument : targetFormal.getTypeArguments()) {
            if (argument instanceof TypeVariable variable) {
                fixed.add(variable.asElement());
            }
        }
        return formal.getTypeArguments().stream().allMatch(argument ->
                argument instanceof TypeVariable variable && fixed.contains(variable.asElement()));
    }

    private static DeclaredType projection(JavaSource source, DeclaredType initial, Element target) {
        var queue = new ArrayDeque<TypeMirror>();
        queue.add(initial);
        var seen = new HashSet<Element>();
        while (!queue.isEmpty()) {
            var node = queue.removeFirst();
            if (!(node instanceof DeclaredType current) || unknown(current) || !seen.add(current.asElement())) {
                continue;
            }
            if (current.asElement().equals(target)) {
                return current;
            }
            queue.addAll(source.types.directSupertypes(current));
        }
        return null;
    }

    private static boolean notFixed(TypeMirror value) {
        return unknown(value) || value.getKind() == TypeKind.WILDCARD || value.getKind() == TypeKind.TYPEVAR;
    }

    private static boolean unknown(TypeMirror value) {
        return value == null || value.getKind() == TypeKind.ERROR;
    }
}
