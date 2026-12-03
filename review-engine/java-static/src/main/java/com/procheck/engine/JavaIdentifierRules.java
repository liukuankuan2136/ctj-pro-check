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

import java.util.Set;

final class JavaIdentifierRules {
    private JavaIdentifierRules() {}

    abstract static class DeclarationNames extends LexicalDetector {
        @Override String coverageGap() { return "无法从原始 Java token 核对声明名称的位置"; }

        abstract boolean invalid(String name);
        abstract String title();
        abstract String guidance();

        @Override void inspect(Input input, JavaSource source, String revision, String path,
                               JavaLexical lexical, Check result) {
            Tree part = source.unit.getPackageName();
            while (part instanceof MemberSelectTree selector) {
                reportPackageSegment(source, revision, path, result, selector, selector.getIdentifier().toString());
                part = selector.getExpression();
            }
            if (part instanceof IdentifierTree leading) {
                reportPackageSegment(source, revision, path, result, leading, leading.getName().toString());
            }
            new Symbols(source) {
                @Override public Void visitClass(ClassTree tree, Void unused) {
                    String declared = tree.getSimpleName().toString();
                    if (invalid(declared)) {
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
                    if (tree.getReturnType() != null && invalid(declared)) {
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
                    if (invalid(declared)) {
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
                    report(source, revision, path, result, kind, declared, symbol(), source.line(token.start()));
                }

                private long start(Tree tree) { return source.positions.getStartPosition(source.unit, tree); }
                private long end(Tree tree) { return source.positions.getEndPosition(source.unit, tree); }
            }.scan(source.unit, null);
        }

        private void reportPackageSegment(JavaSource source, String revision, String path, Check result,
                                          Tree node, String segment) {
            if (invalid(segment)) {
                report(source, revision, path, result, "package", segment, source.packageName(), source.end(node));
            }
        }

        private void report(JavaSource source, String revision, String path, Check result,
                            String kind, String name, String owner, int line) {
            result.hits.add(new Hit(kind + ":" + owner + ":" + name, title(),
                    "声明名称 " + name + " 与规则不符。", guidance(),
                    Review.evidence(revision, path, source.text, line, line, owner)));
        }

        private static JavaLexical.Token findName(JavaLexical lexical, String name, long start, long limit,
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
            return name.startsWith("_") || name.startsWith("$") || name.endsWith("_") || name.endsWith("$");
        }

        @Override String title() { return "声明标识符首尾使用下划线或美元符"; }
        @Override String guidance() { return "改写声明的首尾字符，并同步所有引用及对外契约。"; }
    }

    static final class HanNames extends DeclarationNames {
        @Override public String id() { return "java.identifier-han"; }

        @Override boolean invalid(String name) {
            return name.codePoints().anyMatch(character -> Character.UnicodeScript.of(character) == Character.UnicodeScript.HAN);
        }

        @Override String title() { return "源码标识符使用汉字"; }
        @Override String guidance() { return "使用能表达同一含义的英文命名，并同步引用。"; }
    }
}
