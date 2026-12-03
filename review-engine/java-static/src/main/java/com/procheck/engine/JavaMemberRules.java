package com.procheck.engine;

import com.procheck.engine.JavaRules.AttributedDetector;
import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.ImportTree;
import com.sun.source.tree.MemberSelectTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.util.TreePath;

import javax.lang.model.element.Element;
import javax.lang.model.element.ElementKind;
import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.Modifier;
import javax.lang.model.element.PackageElement;
import javax.lang.model.element.TypeElement;
import javax.lang.model.type.ArrayType;
import javax.lang.model.type.DeclaredType;
import javax.lang.model.type.TypeKind;
import javax.lang.model.type.TypeMirror;
import javax.lang.model.type.WildcardType;
import java.util.ArrayDeque;
import java.util.HashSet;

final class JavaMemberRules {
    private JavaMemberRules() {}

    static final class StaticOwner extends AttributedDetector {
        @Override public String id() { return "java.static-member-owner"; }
        @Override String coverageGap() { return "无法确认成员声明或限定表达式对应的类型"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            new Symbols(source) {
                @Override public Void visitImport(ImportTree imported, Void unused) {
                    return null;
                }

                @Override public Void visitMemberSelect(MemberSelectTree selection, Void unused) {
                    String name = selection.getIdentifier().toString();
                    if (name.equals("class") || name.equals("this") || name.equals("super")) {
                        return super.visitMemberSelect(selection, unused);
                    }
                    var receiver = new TreePath(getCurrentPath(), selection.getExpression());
                    Element qualifier = source.element(receiver);
                    TypeMirror receiverType = source.type(receiver);
                    Element member = source.element(getCurrentPath());
                    if (qualifier instanceof PackageElement || member instanceof TypeElement && !unresolved(member.asType())) {
                        return super.visitMemberSelect(selection, unused);
                    }
                    if (unresolved(receiverType) || member == null || unresolved(member.asType())) {
                        result.unknown = true;
                    } else if (!(qualifier instanceof TypeElement) && member.getModifiers().contains(Modifier.STATIC)
                            && (member.getKind().isField() || member.getKind() == ElementKind.METHOD)
                            && member.getEnclosingElement() instanceof TypeElement owner) {
                        String declaringType = owner.getQualifiedName().toString();
                        String displayName = declaringType.isEmpty() ? owner.getSimpleName().toString() : declaringType;
                        result.hits.add(new Hit("static-owner:" + symbol() + ":" + displayName + ":" + member,
                                "通过实例限定静态成员", "静态成员 " + name + " 声明于 " + displayName + "。",
                                "改用可访问的类型名限定静态成员。如原实例表达式有副作用，先保留其求值。",
                                Review.evidence(revision, path, source.text, source.start(selection),
                                        source.end(selection), symbol())));
                    }
                    return super.visitMemberSelect(selection, unused);
                }
            }.scan(source.unit, null);
            return result;
        }
    }

    static final class OverrideAnnotation extends AttributedDetector {
        @Override public String id() { return "java.override-annotation"; }
        @Override String coverageGap() { return "缺少可解析的父类型、继承方法或覆写注解声明"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            new Symbols(source) {
                @Override public Void visitMethod(MethodTree tree, Void unused) {
                    if (tree.getReturnType() != null && source.positions.getEndPosition(source.unit, tree) >= 0) {
                        inspect(tree);
                    }
                    return super.visitMethod(tree, unused);
                }

                private void inspect(MethodTree tree) {
                    if (!(source.element(getCurrentPath()) instanceof ExecutableElement method)
                            || !(method.getEnclosingElement() instanceof TypeElement owner)) {
                        result.unknown = true;
                        return;
                    }
                    var modifiers = method.getModifiers();
                    if (modifiers.contains(Modifier.STATIC) || modifiers.contains(Modifier.PRIVATE)
                            || method.getAnnotationMirrors().stream().anyMatch(annotation ->
                            annotation.getAnnotationType().asElement() instanceof TypeElement type
                                    && type.getQualifiedName().contentEquals("java.lang.Override")
                                    && !unresolved(annotation.getAnnotationType()))) {
                        return;
                    }
                    var inherited = overriddenMethod(source, method, owner);
                    result.unknown |= inherited.incomplete();
                    if (inherited.owner() != null) {
                        report(tree, method, inherited.owner());
                    }
                }

                private void report(MethodTree tree, ExecutableElement method, TypeElement parent) {
                    result.hits.add(new Hit("override-annotation:" + symbol() + ":" + method,
                            "覆写方法缺少 @Override", "该方法覆写 " + parent.getQualifiedName() + " 中的方法。",
                            "在覆写方法上添加 java.lang.Override 并复扫。",
                            Review.evidence(revision, path, source.text, source.start(tree), source.start(tree), symbol())));
                }
            }.scan(source.unit, null);
            return result;
        }
    }

    record OverriddenMethod(TypeElement owner, boolean incomplete) {}

    /** 在固定 Git 快照的类型层级中区分已知覆写、可确认无覆写和缺少依赖。 */
    static OverriddenMethod overriddenMethod(JavaSource source, ExecutableElement method, TypeElement owner) {
        if (incompleteSignature(method)) {
            return new OverriddenMethod(null, true);
        }
        boolean incomplete = false;
        var ancestors = new ArrayDeque<TypeMirror>();
        var seen = new HashSet<TypeElement>();
        addParents(owner, ancestors);
        while (!ancestors.isEmpty()) {
            var current = ancestors.removeFirst();
            if (incompleteType(current)) {
                incomplete = true;
                continue;
            }
            if (!(current instanceof DeclaredType declared)
                    || !(declared.asElement() instanceof TypeElement parent) || !seen.add(parent)) {
                continue;
            }
            for (var possible : parent.getEnclosedElements()) {
                if (!(possible instanceof ExecutableElement candidate) || candidate.getKind() != ElementKind.METHOD
                        || !candidate.getSimpleName().equals(method.getSimpleName())
                        || candidate.getModifiers().contains(Modifier.STATIC)
                        || candidate.getModifiers().contains(Modifier.PRIVATE)) {
                    continue;
                }
                if (incompleteSignature(candidate)) {
                    incomplete = true;
                } else if (source.elements.overrides(method, candidate, owner)) {
                    return new OverriddenMethod(parent, incomplete);
                }
            }
            addParents(parent, ancestors);
        }
        return new OverriddenMethod(null, incomplete);
    }

    private static void addParents(TypeElement type, ArrayDeque<TypeMirror> ancestors) {
        if (type.getSuperclass().getKind() != TypeKind.NONE) {
            ancestors.add(type.getSuperclass());
        }
        ancestors.addAll(type.getInterfaces());
    }

    private static boolean unresolved(TypeMirror type) {
        return type == null || type.getKind() == TypeKind.ERROR;
    }

    private static boolean incompleteSignature(ExecutableElement method) {
        return incompleteType(method.getReturnType())
                || method.getParameters().stream().anyMatch(parameter -> incompleteType(parameter.asType()));
    }

    private static boolean incompleteType(TypeMirror type) {
        if (type == null) {
            return false;
        }
        return switch (type.getKind()) {
            case ERROR -> true;
            case ARRAY -> incompleteType(((ArrayType) type).getComponentType());
            case DECLARED -> ((DeclaredType) type).getTypeArguments().stream().anyMatch(JavaMemberRules::incompleteType);
            case WILDCARD -> {
                var wildcard = (WildcardType) type;
                yield incompleteType(wildcard.getExtendsBound()) || incompleteType(wildcard.getSuperBound());
            }
            default -> false;
        };
    }
}
