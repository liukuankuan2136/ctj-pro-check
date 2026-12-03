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
import com.sun.source.tree.CompilationUnitTree;
import com.sun.source.tree.DoWhileLoopTree;
import com.sun.source.tree.EnhancedForLoopTree;
import com.sun.source.tree.ForLoopTree;
import com.sun.source.tree.IfTree;
import com.sun.source.tree.LambdaExpressionTree;
import com.sun.source.tree.LabeledStatementTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.tree.ModifiersTree;
import com.sun.source.tree.ModuleTree;
import com.sun.source.tree.NewClassTree;
import com.sun.source.tree.StatementTree;
import com.sun.source.tree.SwitchExpressionTree;
import com.sun.source.tree.SwitchTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.TryTree;
import com.sun.source.tree.WhileLoopTree;
import com.sun.source.util.TreePath;

import java.util.BitSet;
import java.util.HashMap;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Map;

final class JavaIndentation extends LexicalDetector {
    private static final int LEVEL_WIDTH = 4;

    private record Anchor(int spaces, String symbol, String kind) {}

    @Override public String id() { return "java.four-space-indentation"; }

    @Override void inspect(Input input, JavaSource source, String revision, String path,
                           JavaLexical lexical, Check result) {
        String[] lines = source.text.split("\n", -1);
        var literalLines = new BitSet();
        for (var token : lexical.tokens) {
            if (lexical.raw(token).startsWith("\"\"\"")) {
                literalLines.set(source.line(token.start()) + 1, source.line(token.end() - 1) + 1);
            }
        }
        var anchors = new HashMap<Integer, Anchor>();
        new Symbols(source) {
            final Map<Tree, Integer> depths = new IdentityHashMap<>();

            @Override public Void scan(Tree tree, Void unused) {
                if (tree != null) {
                    var parentPath = getCurrentPath();
                    if (parentPath != null) {
                        Tree parent = parentPath.getLeaf();
                        int depth = depths.get(parent) + nestedLevels(parentPath, tree);
                        depths.put(tree, depth);
                        recordAnchors(tree, parent, depth);
                    } else {
                        depths.put(tree, 0);
                    }
                }
                return super.scan(tree, unused);
            }

            private int nestedLevels(TreePath parentPath, Tree child) {
                Tree parent = parentPath.getLeaf();
                if (parent instanceof BlockTree || parent instanceof ModuleTree
                        || parent instanceof ClassTree && (child instanceof StatementTree || child instanceof MethodTree)
                        || (parent instanceof SwitchTree || parent instanceof SwitchExpressionTree)
                        && child instanceof CaseTree
                        || parent instanceof CaseTree branch && branch.getCaseKind() == CaseTree.CaseKind.STATEMENT
                        && child instanceof StatementTree) {
                    return 1;
                }
                if (!(child instanceof BlockTree) && controlBody(parent, child)) {
                    return 1;
                }
                if (parent instanceof LambdaExpressionTree && child instanceof BlockTree
                        || parent instanceof NewClassTree && child instanceof ClassTree) {
                    // 实参中的匿名类或 lambda 可从续行开始，其成员和右括号随表达式层级缩进。
                    var enclosing = parentPath.getParentPath();
                    while (enclosing != null && !(enclosing.getLeaf() instanceof StatementTree)
                            && !(enclosing.getLeaf() instanceof LambdaExpressionTree)) {
                        enclosing = enclosing.getParentPath();
                    }
                    if (enclosing != null && source.start(parent) > source.start(enclosing.getLeaf())) {
                        return 1;
                    }
                }
                return 0;
            }

            private void recordAnchors(Tree tree, Tree parent, int depth) {
                if (parent instanceof CompilationUnitTree || parent instanceof ModuleTree
                        || parent instanceof BlockTree || parent instanceof ClassTree
                        && (tree instanceof StatementTree || tree instanceof MethodTree)
                        || tree instanceof BlockTree || tree instanceof CaseTree || tree instanceof CatchTree
                        || controlBody(parent, tree)
                        || parent instanceof CaseTree branch && branch.getStatements() != null
                        && tree instanceof StatementTree) {
                    anchor(lexical.firstCodeAtOrAfter(start(tree)), depth, tree.getKind().name());
                    ModifiersTree modifiers = tree instanceof ClassTree type ? type.getModifiers()
                            : tree instanceof MethodTree method ? method.getModifiers() : null;
                    if (modifiers != null && end(modifiers) >= 0) {
                        anchor(lexical.firstCodeAtOrAfter(end(modifiers)), depth, tree.getKind().name());
                    }
                }
                if (tree instanceof BlockTree || tree instanceof ClassTree || tree instanceof SwitchTree
                        || tree instanceof SwitchExpressionTree || tree instanceof ModuleTree) {
                    var close = lexical.lastCodeBefore(end(tree));
                    if (close != null && lexical.raw(close).equals("}")) {
                        anchor(close, depth, tree.getKind() + ":close");
                    }
                }
                if (tree instanceof IfTree branch && branch.getElseStatement() != null) {
                    keywordAfter(end(branch.getThenStatement()), "else", depth);
                } else if (tree instanceof DoWhileLoopTree loop) {
                    keywordAfter(end(loop.getStatement()), "while", depth);
                } else if (tree instanceof TryTree statement && statement.getFinallyBlock() != null) {
                    var catches = statement.getCatches();
                    Tree previous = catches.isEmpty() ? statement.getBlock() : catches.get(catches.size() - 1);
                    keywordAfter(end(previous), "finally", depth);
                }
            }

            private void keywordAfter(long offset, String expected, int depth) {
                var token = lexical.firstCodeAtOrAfter(offset);
                if (token != null && lexical.raw(token).equals(expected)) {
                    anchor(token, depth, expected);
                }
            }

            private void anchor(Token token, int depth, String kind) {
                if (token == null) {
                    return;
                }
                int line = source.line(token.start());
                // javac 的列会展开制表符，直接从原始文本寻找物理行首。
                int startOfLine = source.text.lastIndexOf('\n', token.start() - 1) + 1;
                if (source.text.substring(startOfLine, token.start()).isBlank()) {
                    anchors.putIfAbsent(line, new Anchor(depth * LEVEL_WIDTH, symbol(), kind));
                }
            }

            private long start(Tree tree) { return source.positions.getStartPosition(source.unit, tree); }
            private long end(Tree tree) { return source.positions.getEndPosition(source.unit, tree); }
        }.scan(source.unit, null);
        for (int index = 0; index < lines.length; index++) {
            int line = index + 1;
            String content = lines[index];
            if (content.isBlank() || literalLines.get(line)) {
                continue;
            }
            String prefix = content.substring(0, content.length() - content.stripLeading().length());
            var anchor = anchors.get(line);
            boolean tab = prefix.indexOf('\t') >= 0;
            if (!tab && (anchor == null || prefix.equals(" ".repeat(anchor.spaces())))) {
                continue;
            }
            String symbol = anchor == null ? null : anchor.symbol();
            String key = "java-indent:" + symbol + ":" + (anchor == null ? "unanchored" : anchor.kind())
                    + ":" + content.strip();
            String message = tab ? "行首缩进包含实际 Tab 字符。"
                    : "此语法层级需要 " + anchor.spaces() + " 个普通空格缩进。";
            var evidence = Review.evidence(revision, path, source.text, line, line, symbol);
            Map<String, Object> details = Map.of("containsTab", tab, "prefixCharacters", prefix.length(),
                    "expectedSpaces", anchor == null ? "CONTINUATION_OR_COMMENT" : anchor.spaces());
            result.hits.add(new Hit(key, "Java 缩进不符合四空格规范", message,
                    "按每个语法层级四个普通空格调整行首缩进。",
                    List.of(evidence), List.of(evidence), null, null, details));
        }
    }

    private static boolean controlBody(Tree parent, Tree child) {
        return parent instanceof IfTree branch && (child == branch.getThenStatement()
                || child == branch.getElseStatement() && !(child instanceof IfTree))
                || parent instanceof ForLoopTree forLoop && child == forLoop.getStatement()
                || parent instanceof EnhancedForLoopTree eachLoop && child == eachLoop.getStatement()
                || parent instanceof WhileLoopTree whileLoop && child == whileLoop.getStatement()
                || parent instanceof DoWhileLoopTree doLoop && child == doLoop.getStatement()
                || parent instanceof LabeledStatementTree labeled && child == labeled.getStatement();
    }
}
