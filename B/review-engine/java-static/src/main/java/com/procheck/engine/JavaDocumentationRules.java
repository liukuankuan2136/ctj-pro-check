package com.procheck.engine;

import com.procheck.engine.JavaLayoutRules.LexicalDetector;
import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.doctree.DocCommentTree;
import com.sun.source.doctree.ErroneousTree;
import com.sun.source.tree.ClassTree;
import com.sun.source.tree.CompilationUnitTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.VariableTree;
import com.sun.source.util.DocTreeScanner;
import com.sun.source.util.TreePath;

import java.util.HashSet;
import java.util.List;

final class JavaDocumentationRules {
    private JavaDocumentationRules() {}

    static final class DeclarationComment extends LexicalDetector {
        @Override public String id() { return "java.declaration-javadoc"; }

        @Override void inspect(Input input, JavaSource source, String revision, String path,
                               JavaLexical lexical, Check result) {
            new Symbols(source) {
                @Override public Void visitClass(ClassTree declaration, Void unused) {
                    var parent = getCurrentPath().getParentPath();
                    if (parent != null && (parent.getLeaf() instanceof CompilationUnitTree
                            || parent.getLeaf() instanceof ClassTree)) {
                        examine(getCurrentPath(), "type:" + declaration.getSimpleName());
                    }
                    return super.visitClass(declaration, unused);
                }

                @Override public Void visitMethod(MethodTree declaration, Void unused) {
                    String signature = declaration.getName() + "(" + String.join(",", declaration.getParameters()
                            .stream().map(parameter -> parameter.getType().toString()).toList()) + ")";
                    examine(getCurrentPath(), "method:" + signature);
                    return super.visitMethod(declaration, unused);
                }

                @Override public Void visitVariable(VariableTree declaration, Void unused) {
                    var parent = getCurrentPath().getParentPath();
                    if (parent != null && parent.getLeaf() instanceof ClassTree) {
                        examine(getCurrentPath(), "field:" + declaration.getName());
                    }
                    return super.visitVariable(declaration, unused);
                }

                private void examine(TreePath declaration, String name) {
                    long start = source.positions.getStartPosition(source.unit, declaration.getLeaf());
                    if (start < 0) {
                        return;
                    }
                    var javadoc = source.docTrees.getDocCommentTree(declaration);
                    if (javadoc != null && !malformed(javadoc)) {
                        return;
                    }
                    var comment = lexical.lastTokenBefore(start);
                    if (!leadingDeclarationComment(source, comment, declaration.getLeaf())) {
                        return;
                    }
                    String content = lexical.raw(comment);
                    if (content.contains("SPDX-License-Identifier:") || content.contains("SPDX-FileCopyrightText:")) {
                        return;
                    }
                    String reason = javadoc == null ? "声明说明使用了普通注释。" : "声明的 Javadoc 包含无法解析的语法。";
                    int first = source.line(comment.start());
                    int last = source.line(comment.end() - 1);
                    result.hits.add(new Hit("declaration-javadoc:" + symbol() + ":" + name,
                            "声明注释未使用有效的 Javadoc", reason,
                            "使用 /** ... */ 编写对应类、字段或方法的声明说明，并保留原有含义。",
                            Review.evidence(revision, path, source.text, first, last, symbol())));
                }
            }.scan(source.unit, null);
        }

        private static boolean leadingDeclarationComment(JavaSource source, JavaLexical.Token token, Tree declaration) {
            if (token == null || !token.isComment() || source.start(declaration) - source.line(token.end() - 1) > 1) {
                return false;
            }
            int lineStart = lineStart(source, token.start());
            return source.text.substring(lineStart, token.start()).isBlank();
        }

        private static boolean malformed(DocCommentTree doc) {
            var checker = new DocTreeScanner<Boolean, Void>() {
                @Override public Boolean visitErroneous(ErroneousTree tree, Void unused) { return true; }
                @Override public Boolean reduce(Boolean next, Boolean found) {
                    return Boolean.TRUE.equals(next) || Boolean.TRUE.equals(found);
                }
            };
            return Boolean.TRUE.equals(checker.scan(doc, null));
        }
    }

    static final class MethodCommentPosition extends LexicalDetector {
        @Override public String id() { return "java.method-comment-position"; }

        @Override void inspect(Input input, JavaSource source, String revision, String path,
                               JavaLexical lexical, Check result) {
            List<?> directives = (List<?>) input.parameters().getOrDefault("commentDirectivePrefixes", List.of());
            var visited = new HashSet<Integer>();
            new Symbols(source) {
                @Override public Void visitMethod(MethodTree method, Void unused) {
                    super.visitMethod(method, unused);
                    if (method.getBody() != null) {
                        check(method);
                    }
                    return null;
                }

                private void check(MethodTree method) {
                    long first = source.positions.getStartPosition(source.unit, method.getBody());
                    long last = source.positions.getEndPosition(source.unit, method.getBody());
                    if (first < 0 || last <= first) {
                        result.unknown = true;
                        return;
                    }
                    for (var token : lexical.tokensIn(first, last)) {
                        if (token.isComment() && visited.add(token.start())) {
                            examine(method, token, last);
                        }
                    }
                }

                private void examine(MethodTree method, JavaLexical.Token token, long bodyEnd) {
                    String content = lexical.raw(token);
                    String words = content.substring(2).stripLeading();
                    if (words.isBlank() || directives.stream().anyMatch(prefix -> words.startsWith((String) prefix))) {
                        return;
                    }
                    int start = lineStart(source, token.start());
                    String reason;
                    if (!source.text.substring(start, token.start()).isBlank()) {
                        reason = "方法内的说明注释与代码位于同一行。";
                    } else {
                        var next = lexical.firstCodeAtOrAfter(token.end());
                        if (next == null || next.start() >= bodyEnd || lexical.raw(next).equals("}")
                                || next.start() - lineStart(source, next.start()) == token.start() - start) {
                            return;
                        }
                        reason = "说明注释与后续语句的起始列未对齐。";
                    }
                    String context = symbol() + "/" + method.getName() + "(" + String.join(",", method.getParameters()
                            .stream().map(parameter -> parameter.getType().toString()).toList()) + ")";
                    result.hits.add(new Hit("method-comment-position:" + context + ":" + content.strip(),
                            "方法内说明注释的位置不符合规约", reason,
                            "把说明写在相应语句上方的独立行，并按语句缩进。已登记的工具指令沿用例外。",
                            Review.evidence(revision, path, source.text, source.line(token.start()),
                                    source.line(token.end() - 1), context)));
                }
            }.scan(source.unit, null);
        }
    }

    private static int lineStart(JavaSource source, int offset) {
        return source.text.lastIndexOf('\n', offset - 1) + 1;
    }
}
