package com.procheck.engine;

import com.procheck.engine.JavaRules.AttributedDetector;
import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.IdentifierTree;
import com.sun.source.tree.ImportTree;
import com.sun.source.tree.MemberReferenceTree;
import com.sun.source.tree.MemberSelectTree;
import com.sun.source.tree.MethodInvocationTree;
import com.sun.source.tree.NewClassTree;
import com.sun.source.tree.ParameterizedTypeTree;
import com.sun.source.tree.Tree;
import com.sun.source.util.TreePath;
import javax.lang.model.element.Element;
import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.TypeElement;
import javax.lang.model.type.TypeKind;
import java.util.Collections;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Map;

/** 按已解析符号核对 Java 类型、方法和构造器的弃用声明。 */
final class JavaDeprecatedApi extends AttributedDetector {
    @Override public String id() { return "java.deprecated-api-use"; }
    @Override String coverageGap() { return "存在无法解析的调用，或扫描 JDK 与登记的目标 Java 版本不一致"; }

    @Override Check check(Input input, JavaSource source, String revision, String path) {
        var result = new Check();
        String scanningRelease = Integer.toString(Runtime.version().feature());
        boolean platformMatches = scanningRelease.equals(input.parameters().getOrDefault("targetJavaFeature", scanningRelease));
        var ownedQualifiers = Collections.newSetFromMap(new IdentityHashMap<Tree, Boolean>());
        new Symbols(source) {
            @Override public Void visitImport(ImportTree imported, Void unused) { return null; }

            @Override public Void visitNewClass(NewClassTree creation, Void unused) {
                Tree identifier = creation.getIdentifier();
                Tree owner = identifier instanceof ParameterizedTypeTree generic ? generic.getType() : identifier;
                checkInvocation(creation, getCurrentPath(), owner);
                return super.visitNewClass(creation, unused);
            }

            @Override public Void visitMethodInvocation(MethodInvocationTree call, Void unused) {
                var selected = new TreePath(getCurrentPath(), call.getMethodSelect());
                Tree qualifier = call.getMethodSelect() instanceof MemberSelectTree qualified ? qualified.getExpression() : null;
                checkInvocation(call, selected, qualifier);
                return super.visitMethodInvocation(call, unused);
            }

            @Override public Void visitMemberReference(MemberReferenceTree reference, Void unused) {
                checkInvocation(reference, getCurrentPath(), reference.getQualifierExpression());
                return super.visitMemberReference(reference, unused);
            }

            @Override public Void visitIdentifier(IdentifierTree identifier, Void unused) {
                checkTypeUse(identifier);
                return super.visitIdentifier(identifier, unused);
            }

            @Override public Void visitMemberSelect(MemberSelectTree selection, Void unused) {
                checkTypeUse(selection);
                return super.visitMemberSelect(selection, unused);
            }

            private void checkInvocation(Tree operation, TreePath selection, Tree qualifier) {
                if (source.positions.getEndPosition(source.unit, operation) < 0) {
                    return;
                }
                var type = source.type(selection);
                if (type == null || type.getKind() == TypeKind.ERROR
                        || !(source.element(selection) instanceof ExecutableElement method)
                        || !(method.getEnclosingElement() instanceof TypeElement owner)) {
                    result.unknown = true;
                    return;
                }
                if (checkPlatform(owner)) {
                    return;
                }
                Element deprecated = source.elements.isDeprecated(method) ? method
                        : source.elements.isDeprecated(owner) ? owner : null;
                if (deprecated != null) {
                    if (qualifier != null) {
                        ownedQualifiers.add(qualifier);
                    }
                    report(operation, owner, deprecated);
                }
            }

            private void checkTypeUse(Tree operation) {
                if (ownedQualifiers.contains(operation)
                        || !(source.element(getCurrentPath()) instanceof TypeElement type)
                        || source.positions.getEndPosition(source.unit, operation) < 0 || checkPlatform(type)) {
                    return;
                }
                if (source.elements.isDeprecated(type)) {
                    report(operation, type, type);
                }
            }

            private boolean checkPlatform(TypeElement type) {
                var module = source.elements.getModuleOf(type);
                if (platformMatches || module == null) {
                    return false;
                }
                String name = module.getQualifiedName().toString();
                if (name.startsWith("java.") || name.startsWith("jdk.")) {
                    result.unknown = true;
                    return true;
                }
                return false;
            }

            private void report(Tree operation, TypeElement owner, Element declaration) {
                String api = declaration instanceof ExecutableElement ? owner.getQualifiedName() + "#" + declaration
                        : owner.getQualifiedName().toString();
                var location = Review.evidence(revision, path, source.text, source.start(operation),
                        source.end(operation), symbol());
                result.hits.add(new Hit("deprecated-api:" + symbol() + ":" + api, "使用已弃用的 Java API",
                        "已解析的声明 " + api + " 标记为弃用。",
                        "查阅目标版本的替代引导，并核对调用行为和兼容范围。", List.of(location), List.of(location), null, null,
                        Map.of("declaringType", owner.getQualifiedName().toString(), "jdkFeature", scanningRelease)));
            }
        }.scan(source.unit, null);
        return result;
    }
}
