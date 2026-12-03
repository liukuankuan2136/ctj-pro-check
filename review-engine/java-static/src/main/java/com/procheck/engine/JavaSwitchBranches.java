package com.procheck.engine;

import com.procheck.engine.JavaLayoutRules.LexicalDetector;
import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.BlockTree;
import com.sun.source.tree.CaseTree;
import com.sun.source.tree.IfTree;
import com.sun.source.tree.StatementTree;
import com.sun.source.tree.SwitchExpressionTree;
import com.sun.source.tree.SwitchTree;
import com.sun.source.tree.Tree;
import com.sun.source.util.TreePath;
import javax.lang.model.element.Element;
import javax.lang.model.element.ElementKind;
import javax.lang.model.element.TypeElement;
import javax.lang.model.type.DeclaredType;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;

/** 分开核对语句型 switch 的默认分支和表达式的穷尽性。 */
final class JavaSwitchBranches extends LexicalDetector {
    @Override public String id() { return "java.switch-branch-control"; }
    @Override boolean requiresSymbols() { return true; }
    @Override String coverageGap() { return "原始注释、复杂分支的退出路径或 switch 表达式的穷尽性无法确认"; }

    @Override void inspect(Input input, JavaSource source, String revision, String path,
                           JavaLexical lexical, Check result) {
        List<?> markers = (List<?>) input.parameters().getOrDefault("fallThroughMarkers",
                List.of("fall through", "fall-through", "fallthrough", "落空到", "继续到"));
        new Symbols(source) {
            @Override public Void visitSwitch(SwitchTree node, Void unused) {
                check(node, node.getExpression(), node.getCases(), false);
                return super.visitSwitch(node, unused);
            }

            @Override public Void visitSwitchExpression(SwitchExpressionTree node, Void unused) {
                check(node, node.getExpression(), node.getCases(), true);
                return super.visitSwitchExpression(node, unused);
            }

            private void check(Tree node, Tree selector, List<? extends CaseTree> cases, boolean expression) {
                var defaultBranch = cases.stream().filter(item -> item.getExpressions().isEmpty()).findFirst().orElse(null);
                String context = symbol() + ":" + selector;
                if (defaultBranch != null && defaultBranch != cases.get(cases.size() - 1)) {
                    report(defaultBranch, context, "default-order", "default 分支应置于最后。");
                } else if (defaultBranch == null && !expression) {
                    report(node, context, "default-missing", "语句型 switch 缺少最后的 default 分支。");
                } else if (defaultBranch == null) {
                    var exhaustiveness = enumCoverage(selector, cases);
                    if (exhaustiveness == Exhaustiveness.INCOMPLETE) {
                        report(node, context, "enum-incomplete", "switch 表达式缺少已知的枚举分支。");
                    } else if (exhaustiveness == Exhaustiveness.UNKNOWN) {
                        result.unknown = true;
                    }
                }
                for (int index = 0; index + 1 < cases.size(); index++) {
                    var current = cases.get(index);
                    var statements = current.getStatements();
                    if (current.getCaseKind() == CaseTree.CaseKind.RULE || statements == null || statements.isEmpty()) {
                        continue;
                    }
                    var last = statements.get(statements.size() - 1);
                    var exit = ending(last);
                    if (exit == Exit.TERMINATES || explanation(last, cases.get(index + 1))) {
                        continue;
                    }
                    if (exit == Exit.UNKNOWN) {
                        result.unknown = true;
                    } else {
                        report(current, context, "fall-through:" + current.getExpressions(),
                                "可执行分支可能进入下一个 case，且缺少明确落空说明。");
                    }
                }
            }

            private boolean explanation(StatementTree last, CaseTree next) {
                long start = source.positions.getEndPosition(source.unit, last);
                long end = source.positions.getStartPosition(source.unit, next);
                if (start < 0 || end <= start) {
                    return false;
                }
                return lexical.tokensIn(start, end).stream().filter(JavaLexical.Token::isComment)
                        .map(lexical::raw).map(comment -> comment.toLowerCase(Locale.ROOT))
                        .anyMatch(comment -> markers.stream().anyMatch(marker ->
                                comment.contains(marker.toString().toLowerCase(Locale.ROOT))));
            }

            private Exhaustiveness enumCoverage(Tree selector, List<? extends CaseTree> cases) {
                var type = source.type(new TreePath(getCurrentPath(), selector));
                if (!(type instanceof DeclaredType declared) || !(declared.asElement() instanceof TypeElement owner)
                        || owner.getKind() != ElementKind.ENUM) {
                    return Exhaustiveness.UNKNOWN;
                }
                var labels = new HashSet<Element>();
                for (var entry : cases) {
                    var casePath = new TreePath(getCurrentPath(), entry);
                    for (var label : entry.getExpressions()) {
                        var element = source.element(new TreePath(casePath, label));
                        if (element == null || element.getKind() != ElementKind.ENUM_CONSTANT) {
                            return Exhaustiveness.UNKNOWN;
                        }
                        labels.add(element);
                    }
                }
                boolean complete = owner.getEnclosedElements().stream()
                        .filter(element -> element.getKind() == ElementKind.ENUM_CONSTANT).allMatch(labels::contains);
                return complete ? Exhaustiveness.COMPLETE : Exhaustiveness.INCOMPLETE;
            }

            private void report(Tree evidence, String context, String key, String reason) {
                int line = source.start(evidence);
                result.hits.add(new Hit("switch-branch:" + context + ":" + key, "switch 分支结束或默认路径不符合规约",
                        reason, "明确各分支的结束动作及默认路径。确有需要时说明落空路径。",
                        Review.evidence(revision, path, source.text, line, line, context)));
            }
        }.scan(source.unit, null);
    }

    private enum Exit { TERMINATES, REACHES_NEXT, UNKNOWN }
    private enum Exhaustiveness { COMPLETE, INCOMPLETE, UNKNOWN }

    private static Exit ending(StatementTree statement) {
        return switch (statement.getKind()) {
            case BREAK, CONTINUE, RETURN, THROW, YIELD -> Exit.TERMINATES;
            case BLOCK -> {
                var statements = ((BlockTree) statement).getStatements();
                yield statements.isEmpty() ? Exit.REACHES_NEXT : ending(statements.get(statements.size() - 1));
            }
            case IF -> {
                var conditional = (IfTree) statement;
                if (conditional.getElseStatement() == null) {
                    yield Exit.REACHES_NEXT;
                }
                var whenTrue = ending(conditional.getThenStatement());
                var whenFalse = ending(conditional.getElseStatement());
                if (whenTrue == Exit.REACHES_NEXT || whenFalse == Exit.REACHES_NEXT) {
                    yield Exit.REACHES_NEXT;
                }
                yield whenTrue == whenFalse ? whenTrue : Exit.UNKNOWN;
            }
            case EMPTY_STATEMENT, EXPRESSION_STATEMENT, VARIABLE, ASSERT -> Exit.REACHES_NEXT;
            default -> Exit.UNKNOWN;
        };
    }
}
