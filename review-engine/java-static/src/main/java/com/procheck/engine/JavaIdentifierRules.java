package com.procheck.engine;

import com.procheck.engine.JavaLayoutRules.LexicalDetector;
import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.ClassTree;
import com.sun.source.tree.IdentifierTree;
import com.sun.source.tree.MemberSelectTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.tree.NewClassTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.VariableTree;
import com.sun.source.util.TreePath;

import javax.lang.model.element.ElementKind;
import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.Modifier;
import javax.lang.model.element.TypeElement;
import java.util.Set;
import java.util.regex.Pattern;

final class JavaIdentifierRules {
    private JavaIdentifierRules() {}

    abstract static class DeclarationNames extends LexicalDetector {
        @Override String coverageGap() { return "无法从原始 Java token 核对声明名称的位置"; }

        abstract boolean invalid(String name);
        abstract String title();
        abstract String guidance();

        boolean examinesTypesAndPackages() { return true; }
        boolean applies(JavaSource source, TreePath declaration, Check result) { return true; }
        String memberIdentity(JavaSource source, TreePath declaration, String name) { return name; }

        @Override void inspect(Input input, JavaSource source, String revision, String path,
                               JavaLexical lexical, Check result) {
            if (examinesTypesAndPackages()) {
                Tree part = source.unit.getPackageName();
                while (part instanceof MemberSelectTree selector) {
                    reportPackageSegment(source, revision, path, result, selector, selector.getIdentifier().toString());
                    part = selector.getExpression();
                }
                if (part instanceof IdentifierTree leading) {
                    reportPackageSegment(source, revision, path, result, leading, leading.getName().toString());
                }
            }
            new Symbols(source) {
                @Override public Void visitClass(ClassTree tree, Void unused) {
                    String declared = tree.getSimpleName().toString();
                    if (examinesTypesAndPackages() && invalid(declared)) {
                        long modifiersEnd = end(tree.getModifiers());
                        long declaredStart = Math.max(start(tree), modifiersEnd);
                        var keyword = lexical.firstCodeAtOrAfter(declaredStart);
                        if (keyword != null && lexical.raw(keyword).equals("@")) {
                            keyword = lexical.firstCodeAtOrAfter(keyword.end());
                        }
                        var name = keyword == null ? null : lexical.firstCodeAtOrAfter(keyword.end());
                        inspect("type", declared, name);
                    }
                    return super.visitClass(tree, unused);
                }

                @Override public Void visitMethod(MethodTree tree, Void unused) {
                    String declared = tree.getName().toString();
                    if (tree.getReturnType() != null && invalid(declared)
                            && applies(source, getCurrentPath(), result)) {
                        long start = Math.max(start(tree), end(tree.getModifiers()));
                        Tree next = !tree.getParameters().isEmpty() ? tree.getParameters().get(0) : tree.getBody();
                        long limit = next == null ? end(tree) : start(next);
                        long typeEnd = end(tree.getReturnType());
                        if (typeEnd < limit) {
                            start = Math.max(start, typeEnd);
                        }
                        inspect("method", declared, findName(lexical, declared, start, limit, true));
                    }
                    return super.visitMethod(tree, unused);
                }

                @Override public Void visitVariable(VariableTree tree, Void unused) {
                    String declared = tree.getName().toString();
                    if (invalid(declared) && applies(source, getCurrentPath(), result)) {
                        long start = Math.max(start(tree), end(tree.getModifiers()));
                        // 声明末端可含变量名后的数组维度。用受初始化器限制的范围寻找名称。
                        Tree initializer = tree.getInitializer();
                        long limit = initializer == null ? end(tree) : Math.max(start(initializer), start + 1);
                        if (initializer instanceof NewClassTree && tree.getType() != null && end(tree.getType()) < 0) {
                            inspect("variable", declared, lexical.firstCodeAtOrAfter(start(tree.getType())));
                        } else {
                            inspect("variable", declared, findName(lexical, declared, start, limit, false));
                        }
                    }
                    return super.visitVariable(tree, unused);
                }

                private void inspect(String kind, String declared, JavaLexical.Token token) {
                    if (token == null || !lexical.raw(token).equals(declared)) {
                        result.unknown = true;
                        return;
                    }
                    report(source, revision, path, result, kind, declared, symbol(), source.line(token.start()),
                            memberIdentity(source, getCurrentPath(), declared));
                }

                private long start(Tree tree) { return source.positions.getStartPosition(source.unit, tree); }
                private long end(Tree tree) { return source.positions.getEndPosition(source.unit, tree); }
            }.scan(source.unit, null);
        }

        private void reportPackageSegment(JavaSource source, String revision, String path, Check result,
                                          Tree node, String segment) {
            if (invalid(segment)) {
                report(source, revision, path, result, "package", segment, source.packageName(), source.end(node), segment);
            }
        }

        private void report(JavaSource source, String revision, String path, Check result,
                            String kind, String name, String owner, int line, String identity) {
            result.hits.add(new Hit(kind + ":" + owner + ":" + identity, title(),
                    "声明名称 " + name + " 与规则不符。", guidance(),
                    Review.evidence(revision, path, source.text, line, line, owner)));
        }

        static JavaLexical.Token findName(JavaLexical lexical, String name, long start, long limit,
                                                  boolean method) {
            JavaLexical.Token found = null;
            for (var token = lexical.firstCodeAtOrAfter(start); token != null && token.start() < limit;
                 token = lexical.firstCodeAtOrAfter(token.end())) {
                if (!lexical.raw(token).equals(name)) {
                    continue;
                }
                var next = lexical.firstCodeAtOrAfter(token.end());
                if (method) {
                    if (next != null && lexical.raw(next).equals("(")) {
                        return token;
                    }
                } else if (next == null || Set.of("=", ",", ";", ":", ")", "[", "->").contains(lexical.raw(next))
                        || next.start() >= limit) {
                    found = token;
                }
            }
            return found;
        }
    }

    static final class ForbiddenEnds extends DeclarationNames {
        @Override public String id() { return "java.identifier-ends"; }

        @Override boolean invalid(String name) {
            return forbiddenEnds(name);
        }

        @Override String title() { return "声明标识符首尾使用下划线或美元符"; }
        @Override String guidance() { return "改写声明的首尾字符，并同步所有引用及对外契约。"; }
    }

    static final class HanNames extends DeclarationNames {
        @Override public String id() { return "java.identifier-han"; }

        @Override boolean invalid(String name) {
            return containsHan(name);
        }

        @Override String title() { return "源码标识符使用汉字"; }
        @Override String guidance() { return "使用能表达同一含义的英文命名，并同步引用。"; }
    }

    static final class LowerCamel extends DeclarationNames {
        private static final Pattern SHAPE = Pattern.compile("[a-z][A-Za-z0-9]*");

        @Override public String id() { return "java.lower-camel-names"; }
        @Override boolean requiresSymbols() { return true; }
        @Override boolean examinesTypesAndPackages() { return false; }
        @Override String coverageGap() { return "无法定位声明名称或确认公开方法的继承契约"; }

        @Override boolean invalid(String name) {
            return !forbiddenEnds(name) && !containsHan(name) && !SHAPE.matcher(name).matches();
        }

        @Override boolean applies(JavaSource source, TreePath path, Check result) {
            if (source.positions.getEndPosition(source.unit, path.getLeaf()) < 0) {
                return false;
            }
            var symbol = source.element(path);
            if (symbol == null) {
                result.unknown = true;
                return false;
            }
            var modifiers = symbol.getModifiers();
            if (symbol.getKind() == ElementKind.ENUM_CONSTANT
                    || symbol.getKind() == ElementKind.FIELD && modifiers.containsAll(Set.of(Modifier.STATIC, Modifier.FINAL))) {
                return false;
            }
            if (symbol instanceof ExecutableElement method && method.getEnclosingElement() instanceof TypeElement owner
                    && !modifiers.contains(Modifier.STATIC)
                    && (modifiers.contains(Modifier.PUBLIC) || modifiers.contains(Modifier.PROTECTED))) {
                var inherited = JavaMemberRules.overriddenMethod(source, method, owner);
                if (inherited.owner() != null) {
                    return false;
                }
                if (inherited.incomplete()) {
                    result.unknown = true;
                    return false;
                }
            }
            return true;
        }

        @Override String memberIdentity(JavaSource source, TreePath path, String name) {
            if (source.element(path) instanceof ExecutableElement method) {
                return method.toString();
            }
            return name;
        }

        @Override String title() { return "Java 声明未使用小驼峰命名"; }
        @Override String guidance() { return "采用小写字母起首的小驼峰名称，并同步调用方和引用。"; }
    }

    private static boolean containsHan(String name) {
        return name.codePoints().anyMatch(character -> Character.UnicodeScript.of(character) == Character.UnicodeScript.HAN);
    }

    private static boolean forbiddenEnds(String name) {
        return name.startsWith("_") || name.startsWith("$") || name.endsWith("_") || name.endsWith("$");
    }
}
