package com.procheck.engine;

import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.AnnotationTree;
import com.sun.source.tree.ClassTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.util.TreePath;

import javax.lang.model.element.TypeElement;
import javax.lang.model.type.TypeKind;
import java.util.List;
import java.util.Set;

final class JavaTestRules {
    private static final String TESTNG = "org.testng.annotations.Test";
    private static final Set<String> TEST_ANNOTATIONS = Set.of("org.junit.Test", "org.junit.jupiter.api.Test",
            "org.junit.jupiter.api.RepeatedTest", "org.junit.jupiter.api.TestFactory",
            "org.junit.jupiter.api.TestTemplate", "org.junit.jupiter.params.ParameterizedTest", TESTNG);
    private static final Set<String> TEST_NAMES = Set.of("Test", "RepeatedTest", "TestFactory",
            "TestTemplate", "ParameterizedTest");

    private JavaTestRules() {}

    static final class SourceDirectory extends JavaRules.AttributedDetector {
        @Override public String id() { return "java.unit-test-directory"; }
        @Override String coverageGap() { return "不能确认候选注解所属的测试框架"; }

        @Override JavaRules.Check check(Input input, JavaSource source, String revision, String path) {
            var result = new JavaRules.Check();
            if (allowedPath(input, path)) {
                return result;
            }
            // 目录约定只针对可确认的测试。保留无法归属的注解，供用户区分覆盖缺口。
            new JavaRules.Symbols(source) {
                @Override public Void visitClass(ClassTree tree, Void unused) {
                    for (var annotation : tree.getModifiers().getAnnotations()) {
                        inspect(annotation, Set.of(TESTNG), tree.getSimpleName().toString());
                    }
                    return super.visitClass(tree, unused);
                }

                @Override public Void visitMethod(MethodTree tree, Void unused) {
                    String signature = tree.getName() + "(" + String.join(",", tree.getParameters().stream()
                            .map(parameter -> parameter.getType().toString()).toList()) + ")";
                    for (var annotation : tree.getModifiers().getAnnotations()) {
                        inspect(annotation, TEST_ANNOTATIONS, signature);
                    }
                    return super.visitMethod(tree, unused);
                }

                private void inspect(AnnotationTree annotation, Set<String> supported, String declaration) {
                    String name = annotationName(source, getCurrentPath(), annotation);
                    if (name != null && supported.contains(name)) {
                        String location = symbol() + "/" + declaration;
                        result.hits.add(new Hit("unit-test-directory:" + location + ":" + name,
                                "单元测试声明位于测试源码目录外", "测试框架注解 " + name + " 位于 " + path + "。",
                                "将单元测试迁移到 src/test/java，或登记已批准的测试源码根后复验。",
                                Review.evidence(revision, path, source.text, source.start(annotation),
                                        source.end(annotation), location)));
                    } else if (name == null && TEST_NAMES.contains(annotation.getAnnotationType().toString())) {
                        result.unknown = true;
                    }
                }
            }.scan(source.unit, null);
            return result;
        }

        private static boolean allowedPath(Input input, String path) {
            if (("/" + path).contains("/src/test/java/")) {
                return true;
            }
            List<?> roots = (List<?>) input.parameters().getOrDefault("approvedTestSourcePaths", List.of());
            return roots.stream().anyMatch(root -> path.startsWith(root + "/"));
        }
    }

    private static String annotationName(JavaSource source, TreePath parent, AnnotationTree annotation) {
        var annotationPath = new TreePath(parent, annotation);
        var typePath = new TreePath(annotationPath, annotation.getAnnotationType());
        var attributedType = source.type(typePath);
        if (attributedType != null && attributedType.getKind() != TypeKind.ERROR
                && source.element(typePath) instanceof TypeElement type) {
            return type.getQualifiedName().toString();
        }
        String spelling = annotation.getAnnotationType().toString();
        if (spelling.indexOf('.') >= 0) {
            return spelling;
        }
        var imports = source.unit.getImports().stream().filter(imported -> !imported.isStatic())
                .map(imported -> imported.getQualifiedIdentifier().toString())
                .filter(qualified -> qualified.endsWith("." + spelling)).distinct().toList();
        return imports.size() == 1 ? imports.get(0) : null;
    }
}
