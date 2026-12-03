package com.procheck.engine;

import com.procheck.engine.JavaRules.AttributedDetector;
import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.BinaryTree;
import com.sun.source.tree.ClassTree;
import com.sun.source.tree.DoWhileLoopTree;
import com.sun.source.tree.EnhancedForLoopTree;
import com.sun.source.tree.ForLoopTree;
import com.sun.source.tree.LambdaExpressionTree;
import com.sun.source.tree.MemberSelectTree;
import com.sun.source.tree.MethodInvocationTree;
import com.sun.source.tree.ParenthesizedTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.TypeCastTree;
import com.sun.source.tree.VariableTree;
import com.sun.source.tree.WhileLoopTree;
import com.sun.source.util.TreePath;
import javax.lang.model.element.ElementKind;
import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.Modifier;
import javax.lang.model.element.TypeElement;
import javax.lang.model.element.VariableElement;
import javax.lang.model.type.DeclaredType;
import javax.lang.model.type.TypeKind;
import javax.lang.model.type.TypeMirror;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** 通过固定快照中的 Java 符号核对标准 API 的使用契约。 */
final class JavaApiRules {
    private static final Set<String> INTEGRAL_WRAPPERS = Set.of("java.lang.Byte", "java.lang.Short",
            "java.lang.Integer", "java.lang.Long", "java.lang.Character");
    private static final String ARRAY_LIST = "java.util.ArrayList";

    private JavaApiRules() {}

    static final class BoxedIntegralComparison extends AttributedDetector {
        @Override public String id() { return "java.boxed-integral-reference-comparison"; }
        @Override String coverageGap() { return "比较的候选表达式类型无法解析"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            new Symbols(source) {
                @Override public Void visitBinary(BinaryTree tree, Void unused) {
                    var kind = tree.getKind();
                    if (kind == Tree.Kind.EQUAL_TO || kind == Tree.Kind.NOT_EQUAL_TO) {
                        var left = source.type(new TreePath(getCurrentPath(), tree.getLeftOperand()));
                        var right = source.type(new TreePath(getCurrentPath(), tree.getRightOperand()));
                        if (unresolved(left) && (unresolved(right) || boxedIntegral(right))
                                || unresolved(right) && boxedIntegral(left)) {
                            result.unknown = true;
                        } else if (boxedIntegral(left) && boxedIntegral(right) && source.types.isSameType(left, right)) {
                            String group = symbol() + ":" + qualifiedType(left) + ":" + kind;
                            result.hits.add(new Hit("boxed-integral-reference-comparison:" + group,
                                    "整型包装值使用引用相等比较",
                                    "两个 " + qualifiedType(left) + " 操作数使用引用比较，结果会受到对象缓存与来源影响。",
                                    "对于数值相等使用 Objects.equals，或在确定非空后进行基本类型比较。",
                                    Review.evidence(revision, path, source.text, source.start(tree), source.end(tree), symbol())));
                        }
                    }
                    return super.visitBinary(tree, unused);
                }
            }.scan(source.unit, null);
            return result;
        }

        private static boolean boxedIntegral(TypeMirror type) {
            return INTEGRAL_WRAPPERS.contains(qualifiedType(type));
        }
    }

    static final class SubListArrayCast extends AttributedDetector {
        @Override public String id() { return "java.array-list-sublist-cast"; }
        @Override String coverageGap() { return "subList 候选调用或 ArrayList 强转类型无法解析"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            new Symbols(source) {
                final Map<VariableElement, TreePath> finalInitializers = new HashMap<>();

                @Override public Void visitVariable(VariableTree declaration, Void unused) {
                    if (declaration.getInitializer() != null
                            && source.element(getCurrentPath()) instanceof VariableElement variable
                            && variable.getKind() == ElementKind.LOCAL_VARIABLE
                            && variable.getModifiers().contains(Modifier.FINAL)) {
                        finalInitializers.put(variable, new TreePath(getCurrentPath(), declaration.getInitializer()));
                    }
                    return super.visitVariable(declaration, unused);
                }

                @Override public Void visitTypeCast(TypeCastTree cast, Void unused) {
                    var typePath = new TreePath(getCurrentPath(), cast.getType());
                    var type = source.type(typePath);
                    if (qualifiedType(type).equals(ARRAY_LIST) || unresolved(type)) {
                        var expression = new TreePath(getCurrentPath(), cast.getExpression());
                        inspect(cast, type, subList(source, expression, finalInitializers));
                    }
                    return super.visitTypeCast(cast, unused);
                }

                private void inspect(TypeCastTree cast, TypeMirror target, Origin origin) {
                    if (origin == null) {
                        return;
                    }
                    if (unresolved(target) || !origin.resolved) {
                        result.unknown = true;
                        return;
                    }
                    String symbol = symbol();
                    var location = Review.evidence(revision, path, source.text, source.start(cast), source.end(cast), symbol);
                    var call = Review.evidence(revision, path, source.text, source.start(origin.invocation),
                            source.end(origin.invocation), "java.util.ArrayList.subList");
                    result.hits.add(new Hit("array-list-sublist-cast:" + symbol, "ArrayList 子列表被强转为 ArrayList",
                            "java.util.ArrayList.subList 返回列表视图。这个返回值被强制转换为 java.util.ArrayList。",
                            "通过 List 接口使用视图，或用 new ArrayList<>(视图) 得到独立列表。", List.of(location, call),
                            List.of(location), null, null, Map.of()));
                }
            }.scan(source.unit, null);
            return result;
        }

        private record Origin(MethodInvocationTree invocation, boolean resolved) {}

        private static Origin subList(JavaSource source, TreePath initial, Map<VariableElement, TreePath> initializers) {
            var current = initial;
            var aliases = new HashSet<VariableElement>();
            while (true) {
                if (current.getLeaf() instanceof ParenthesizedTree group) {
                    current = new TreePath(current, group.getExpression());
                    continue;
                }
                if (current.getLeaf() instanceof MethodInvocationTree invocation) {
                    return subListInvocation(source, current, invocation);
                }
                if (!(source.element(current) instanceof VariableElement variable) || !aliases.add(variable)) {
                    return null;
                }
                current = initializers.get(variable);
                if (current == null) {
                    return null;
                }
            }
        }

        private static Origin subListInvocation(JavaSource source, TreePath parent, MethodInvocationTree invocation) {
            Tree selection = invocation.getMethodSelect();
            String name = selection instanceof MemberSelectTree member
                    ? member.getIdentifier().toString() : selection.toString();
            if (!name.equals("subList") || invocation.getArguments().size() != 2) {
                return null;
            }
            var selected = new TreePath(parent, selection);
            if (source.element(selected) instanceof ExecutableElement method && !unresolved(source.type(selected))) {
                return method.getEnclosingElement() instanceof TypeElement owner && owner.getQualifiedName().contentEquals(ARRAY_LIST)
                        ? new Origin(invocation, true) : null;
            }
            return new Origin(invocation, false);
        }
    }

    static final class RepeatedRegexCompilation extends AttributedDetector {
        private static final String PATTERN = "java.util.regex.Pattern";
        private static final Set<String> PATTERN_METHODS = Set.of("compile", "matches");
        private static final Set<String> STRING_METHODS = Set.of("matches", "replaceAll", "replaceFirst");
        private static final Set<String> METHODS = Set.of("compile", "matches", "replaceAll", "replaceFirst");

        @Override public String id() { return "java.repeated-regex-compilation"; }
        @Override String coverageGap() { return "循环内的候选正则调用或运行时正则内容无法确定"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            new Symbols(source) {
                @Override public Void visitMethodInvocation(MethodInvocationTree invocation, Void unused) {
                    var selection = invocation.getMethodSelect();
                    String name = selection instanceof MemberSelectTree member
                            ? member.getIdentifier().toString() : selection.toString();
                    if (METHODS.contains(name) && !invocation.getArguments().isEmpty() && repeats(getCurrentPath())) {
                        inspect(invocation, name);
                    }
                    return super.visitMethodInvocation(invocation, unused);
                }

                private void inspect(MethodInvocationTree invocation, String name) {
                    var selection = new TreePath(getCurrentPath(), invocation.getMethodSelect());
                    if (!(source.element(selection) instanceof ExecutableElement method)
                            || !(method.getEnclosingElement() instanceof TypeElement owner)
                            || unresolved(source.type(selection))) {
                        result.unknown = true;
                        return;
                    }
                    String declared = owner.getQualifiedName().toString();
                    boolean applies = declared.equals(PATTERN) && PATTERN_METHODS.contains(name)
                            || declared.equals("java.lang.String") && STRING_METHODS.contains(name);
                    if (!applies) {
                        return;
                    }
                    var argument = invocation.getArguments().get(0);
                    if (!(JavaValueRules.constant(source, new TreePath(getCurrentPath(), argument)) instanceof String regex)) {
                        result.unknown = true;
                        return;
                    }
                    String api = declared + "." + name;
                    result.hits.add(new Hit("regex-in-loop:" + symbol() + ":" + api + ":" + regex,
                            "固定正则在循环中反复编译", "循环重复调用 " + api + "，正则表达式为固定值。",
                            "在循环外预编译并复用 Pattern，保持原匹配或替换语义。",
                            Review.evidence(revision, path, source.text, source.start(invocation), source.end(invocation),
                                    symbol())));
                }
            }.scan(source.unit, null);
            return result;
        }

        private static boolean repeats(TreePath path) {
            Tree child = path.getLeaf();
            for (var parent = path.getParentPath(); parent != null; parent = parent.getParentPath()) {
                Tree scope = parent.getLeaf();
                if (scope instanceof ClassTree || scope instanceof LambdaExpressionTree) {
                    return false;
                }
                if (scope instanceof ForLoopTree loop && (loop.getStatement() == child || loop.getCondition() == child
                        || loop.getUpdate().contains(child))
                        || scope instanceof EnhancedForLoopTree enhanced && enhanced.getStatement() == child
                        || scope instanceof WhileLoopTree || scope instanceof DoWhileLoopTree) {
                    return true;
                }
                child = scope;
            }
            return false;
        }
    }

    private static String qualifiedType(TypeMirror type) {
        return type instanceof DeclaredType declared && declared.asElement() instanceof TypeElement element
                ? element.getQualifiedName().toString() : "";
    }

    private static boolean unresolved(TypeMirror type) {
        return type == null || type.getKind() == TypeKind.ERROR;
    }
}
