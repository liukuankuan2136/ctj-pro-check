package com.procheck.engine;

import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.JavaDetector;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.CatchTree;
import com.sun.source.tree.DoWhileLoopTree;
import com.sun.source.tree.EnhancedForLoopTree;
import com.sun.source.tree.ForLoopTree;
import com.sun.source.tree.IfTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.tree.SwitchExpressionTree;
import com.sun.source.tree.SwitchTree;
import com.sun.source.tree.SynchronizedTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.TryTree;
import com.sun.source.tree.WhileLoopTree;

import java.util.BitSet;
import java.util.List;
import java.util.Map;

final class JavaLayoutRules {
    private JavaLayoutRules() {}

    abstract static class LexicalDetector extends JavaDetector {
        @Override String coverageGap() { return "Unicode 转义使原始标点或注释边界无法核对"; }

        @Override final Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            var lexical = JavaLexical.scan(source.text);
            if (lexical == null) {
                result.unknown = true;
            } else {
                inspect(input, source, revision, path, lexical, result);
            }
            return result;
        }

        abstract void inspect(Input input, JavaSource source, String revision, String path,
                              JavaLexical lexical, Check result);
    }

    static final class LineCommentSpacing extends LexicalDetector {
        @Override public String id() { return "java.line-comment-spacing"; }

        @Override void inspect(Input input, JavaSource source, String revision, String path,
                               JavaLexical lexical, Check result) {
            List<?> directives = (List<?>) input.parameters().getOrDefault("commentDirectivePrefixes", List.of());
            for (var token : lexical.tokens) {
                if (token.kind() != JavaLexical.Kind.LINE_COMMENT) {
                    continue;
                }
                String body = lexical.raw(token).substring(2);
                String content = body.stripLeading();
                if (content.isEmpty() || directives.stream().anyMatch(prefix -> content.startsWith((String) prefix))) {
                    continue;
                }
                if (body.length() - content.length() != 1 || body.charAt(0) != ' ') {
                    int line = source.line(token.start());
                    result.hits.add(new Hit("line-comment-spacing:" + content.stripTrailing(),
                            "双斜线后注释间距不规范", "有内容的行注释在双斜线后应保留一个空格。",
                            "将双斜线和注释内容之间规范为恰好一个普通空格。",
                            Review.evidence(revision, path, source.text, line, line, null)));
                }
            }
        }
    }

    static final class MethodLength extends LexicalDetector {
        private static final int MAX_LINES = 80;

        @Override public String id() { return "java.method-length"; }

        @Override void inspect(Input input, JavaSource source, String revision, String path,
                               JavaLexical lexical, Check result) {
            var commentLines = new BitSet();
            var codeLines = new BitSet();
            for (var token : lexical.tokens) {
                var lines = token.isComment() ? commentLines : codeLines;
                lines.set(source.line(token.start()), source.line(token.end() - 1) + 1);
            }
            commentLines.andNot(codeLines);
            new Symbols(source) {
                @Override public Void visitMethod(MethodTree method, Void unused) {
                    if (method.getBody() != null) {
                        int first = source.start(method);
                        int last = source.end(method);
                        int length = last - first + 1 - commentLines.get(first, last + 1).cardinality();
                        if (length > MAX_LINES) {
                            String signature = symbol() + "/" + method.getName() + "(" + String.join(",",
                                    method.getParameters().stream().map(parameter -> parameter.getType().toString()).toList()) + ")";
                            var location = Review.evidence(revision, path, source.text, first, last, signature);
                            result.hits.add(new Hit("method-length:" + signature, "方法长度超过 80 行",
                                    "从方法声明到结束括号共计 " + length + " 行，排除纯注释行。",
                                    "按职责提取独立方法，并复核边界、资源释放及异常传播。",
                                    List.of(location), List.of(location), null, null,
                                    Map.of("effectiveLines", length, "maxLines", MAX_LINES)));
                        }
                    }
                    return super.visitMethod(method, unused);
                }
            }.scan(source.unit, null);
        }
    }

    static final class ControlKeywordSpacing extends LexicalDetector {
        @Override public String id() { return "java.control-keyword-spacing"; }

        @Override void inspect(Input input, JavaSource source, String revision, String path,
                               JavaLexical lexical, Check result) {
            new Symbols(source) {
                @Override public Void visitIf(IfTree tree, Void unused) {
                    inspect(tree, "if");
                    return super.visitIf(tree, unused);
                }

                @Override public Void visitForLoop(ForLoopTree tree, Void unused) {
                    inspect(tree, "for");
                    return super.visitForLoop(tree, unused);
                }

                @Override public Void visitEnhancedForLoop(EnhancedForLoopTree tree, Void unused) {
                    inspect(tree, "for");
                    return super.visitEnhancedForLoop(tree, unused);
                }

                @Override public Void visitWhileLoop(WhileLoopTree tree, Void unused) {
                    inspect(tree, "while");
                    return super.visitWhileLoop(tree, unused);
                }

                @Override public Void visitDoWhileLoop(DoWhileLoopTree tree, Void unused) {
                    check(source.positions.getStartPosition(source.unit, tree), "do", false);
                    check(source.positions.getEndPosition(source.unit, tree.getStatement()), "while", true);
                    return super.visitDoWhileLoop(tree, unused);
                }

                @Override public Void visitSwitch(SwitchTree tree, Void unused) {
                    inspect(tree, "switch");
                    return super.visitSwitch(tree, unused);
                }

                @Override public Void visitSwitchExpression(SwitchExpressionTree tree, Void unused) {
                    inspect(tree, "switch");
                    return super.visitSwitchExpression(tree, unused);
                }

                @Override public Void visitCatch(CatchTree tree, Void unused) {
                    inspect(tree, "catch");
                    return super.visitCatch(tree, unused);
                }

                @Override public Void visitSynchronized(SynchronizedTree tree, Void unused) {
                    inspect(tree, "synchronized");
                    return super.visitSynchronized(tree, unused);
                }

                @Override public Void visitTry(TryTree tree, Void unused) {
                    if (!tree.getResources().isEmpty()) {
                        inspect(tree, "try");
                    }
                    return super.visitTry(tree, unused);
                }

                private void inspect(Tree tree, String keyword) {
                    check(source.positions.getStartPosition(source.unit, tree), keyword, true);
                }

                private void check(long offset, String keyword, boolean requiresParen) {
                    var control = lexical.firstCodeAtOrAfter(offset);
                    var following = control == null ? null : lexical.firstCodeAtOrAfter(control.end());
                    if (offset < 0 || control == null || following == null || !lexical.raw(control).equals(keyword)
                            || requiresParen && !lexical.raw(following).equals("(")) {
                        result.unknown = true;
                    } else if (!Character.isWhitespace(source.text.charAt(control.end()))) {
                        int line = source.line(control.start());
                        result.hits.add(new Hit("control-spacing:" + symbol() + ":" + keyword,
                                "控制关键字后缺少空格", keyword + " 与后续括号或语句体需要以空白分隔。",
                                "在控制关键字后保留空格。",
                                Review.evidence(revision, path, source.text, line, line, symbol())));
                    }
                }
            }.scan(source.unit, null);
        }
    }
}
