package com.procheck.engine;

import com.procheck.engine.JavaLayoutRules.LexicalDetector;
import com.procheck.engine.JavaLexical.Token;
import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.BlockTree;
import com.sun.source.tree.CaseTree;
import com.sun.source.tree.CatchTree;
import com.sun.source.tree.ClassTree;
import com.sun.source.tree.DoWhileLoopTree;
import com.sun.source.tree.EnhancedForLoopTree;
import com.sun.source.tree.ForLoopTree;
import com.sun.source.tree.IfTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.tree.SwitchExpressionTree;
import com.sun.source.tree.SwitchTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.TryTree;
import com.sun.source.tree.WhileLoopTree;
import com.sun.source.util.TreePath;

import java.util.ArrayDeque;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

final class JavaBraceLayout extends LexicalDetector {
    private static final Set<String> CONTINUATIONS = Set.of("else", "catch", "finally");
    private static final Set<String> EXPRESSION_ENDS = Set.of(";", ",", ")", "]", ".");

    @Override public String id() { return "java.brace-line-layout"; }

    @Override void inspect(Input input, JavaSource source, String revision, String path,
                           JavaLexical lexical, Check result) {
        // 用语法树选择代码块，再查对应的 token，避免将数组、注释和字面量当成代码块。
        var openings = new HashMap<Integer, Token>();
        var stack = new ArrayDeque<Token>();
        for (var token : lexical.tokens) {
            if (lexical.raw(token).equals("{")) {
                stack.push(token);
            } else if (lexical.raw(token).equals("}") && !stack.isEmpty()) {
                openings.put(token.start(), stack.pop());
            }
        }
        new Symbols(source) {
            @Override public Void visitBlock(BlockTree tree, Void unused) {
                var parent = getCurrentPath().getParentPath().getLeaf();
                boolean standalone = parent instanceof BlockTree || parent instanceof ClassTree && !tree.isStatic()
                        || parent instanceof CaseTree branch && branch.getCaseKind() == CaseTree.CaseKind.STATEMENT;
                inspectBlock(tree, parent, standalone, parent.getKind() == Tree.Kind.LAMBDA_EXPRESSION
                        || parent instanceof CaseTree && insideSwitchExpression(getCurrentPath()));
                return super.visitBlock(tree, unused);
            }

            @Override public Void visitClass(ClassTree tree, Void unused) {
                boolean anonymous = tree.getSimpleName().isEmpty();
                inspectBlock(tree, tree, false, anonymous);
                return super.visitClass(tree, unused);
            }

            @Override public Void visitSwitch(SwitchTree tree, Void unused) {
                inspectBlock(tree, tree, false, false);
                return super.visitSwitch(tree, unused);
            }

            @Override public Void visitSwitchExpression(SwitchExpressionTree tree, Void unused) {
                inspectBlock(tree, tree, false, true);
                return super.visitSwitchExpression(tree, unused);
            }

            private boolean insideSwitchExpression(TreePath cursor) {
                var enclosing = cursor.getParentPath().getParentPath().getLeaf();
                return enclosing instanceof SwitchExpressionTree;
            }

            private void inspectBlock(Tree tree, Tree owner, boolean standalone, boolean expression) {
                long start = source.positions.getStartPosition(source.unit, tree);
                long end = source.positions.getEndPosition(source.unit, tree);
                var close = lexical.lastCodeBefore(end);
                if (close == null || !lexical.raw(close).equals("}")) {
                    return;
                }
                var open = openings.get(close.start());
                if (open == null || open.start() < start) {
                    return;
                }
                var previous = lexical.lastCodeBefore(open.start());
                var following = lexical.firstCodeAtOrAfter(close.end());
                int first = source.line(open.start());
                int last = source.line(close.start());
                List<Token> body = lexical.tokensIn(open.end(), close.start());
                if (!standalone && previous != null && source.line(previous.end() - 1) < first) {
                    hit(tree, owner, open, "opening", "左花括号应和块头同行。");
                }
                if (body.isEmpty()) {
                    if (open.end() != close.start()) {
                        hit(tree, owner, open, "empty", "空代码块应连续书写为 {}。");
                    }
                } else {
                    if (source.line(body.get(0).start()) == first) {
                        hit(tree, owner, open, "body-start", "非空代码块的内容应在左花括号后另起一行。");
                    }
                    if (source.line(body.get(body.size() - 1).end() - 1) == last) {
                        hit(tree, owner, close, "body-end", "块内容应在右花括号前结束并换行。");
                    }
                }
                if (following != null) {
                    String next = lexical.raw(following);
                    boolean continuation = CONTINUATIONS.contains(next)
                            || next.equals("while") && owner instanceof DoWhileLoopTree loop
                            && loop.getStatement() == tree;
                    int nextLine = source.line(following.start());
                    if (continuation && nextLine != last) {
                        hit(tree, owner, close, "continuation", "右花括号应与后续 " + next + " 同行。");
                    } else if (!continuation && nextLine == last
                            && !(expression && EXPRESSION_ENDS.contains(next))) {
                        hit(tree, owner, close, "closing", "代码块结束后，后续语句应另起一行。");
                    }
                }
            }

            private void hit(Tree tree, Tree owner, Token token, String check, String message) {
                int line = source.line(token.start());
                String key = "brace-layout:" + symbol() + ":" + owner.getKind() + ":" + tree.getKind()
                        + ":" + header(tree, owner) + ":" + check;
                var evidence = Review.evidence(revision, path, source.text, line, line, symbol());
                result.hits.add(new Hit(key, "花括号与换行不规范", message, "按代码块边界调整花括号和换行。",
                        List.of(evidence), List.of(evidence), null, null, Map.of("check", check)));
            }

            private String header(Tree block, Tree owner) {
                if (owner instanceof ClassTree type) {
                    return type.getSimpleName().toString();
                }
                if (owner instanceof MethodTree method) {
                    return method.getName() + "/" + method.getParameters().stream()
                            .map(parameter -> parameter.getType().toString()).toList();
                }
                if (owner instanceof IfTree branch) {
                    return branch.getCondition() + ":" + (block == branch.getThenStatement() ? "then" : "else");
                }
                if (owner instanceof TryTree statement) {
                    return statement.getResources() + ":" + (block == statement.getBlock() ? "try" : "finally");
                }
                if (owner instanceof CatchTree clause) {
                    return clause.getParameter().toString();
                }
                if (owner instanceof ForLoopTree loop) {
                    return String.valueOf(loop.getCondition());
                }
                if (owner instanceof EnhancedForLoopTree loop) {
                    return loop.getExpression().toString();
                }
                if (owner instanceof WhileLoopTree loop) {
                    return loop.getCondition().toString();
                }
                if (owner instanceof DoWhileLoopTree loop) {
                    return loop.getCondition().toString();
                }
                if (owner instanceof SwitchTree statement) {
                    return statement.getExpression().toString();
                }
                if (owner instanceof SwitchExpressionTree expression) {
                    return expression.getExpression().toString();
                }
                return "";
            }
        }.scan(source.unit, null);
    }
}
