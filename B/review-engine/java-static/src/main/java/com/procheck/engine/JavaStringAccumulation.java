package com.procheck.engine;

import com.procheck.engine.JavaRules.AttributedDetector;
import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.AssignmentTree;
import com.sun.source.tree.BinaryTree;
import com.sun.source.tree.BlockTree;
import com.sun.source.tree.CompoundAssignmentTree;
import com.sun.source.tree.ParenthesizedTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.VariableTree;
import com.sun.source.util.TreePath;
import javax.lang.model.element.ElementKind;
import javax.lang.model.element.VariableElement;
import javax.lang.model.type.TypeKind;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Map;

/** 区分循环中的 String 跨迭代累计与同一迭代内的局部构造。 */
final class JavaStringAccumulation extends AttributedDetector {
    @Override public String id() { return "java.loop-string-accumulation"; }
    @Override String coverageGap() { return "累积变量的类型、作用域或循环中的重置路径无法确认"; }

    private record Accumulation(TreePath update, VariableElement variable, Tree loop, String symbol) {}

    @Override Check check(Input input, JavaSource source, String revision, String path) {
        var result = new Check();
        var declared = new HashMap<VariableElement, TreePath>();
        var independentWrites = new IdentityHashMap<Tree, Map<VariableElement, List<TreePath>>>();
        var candidates = new ArrayList<Accumulation>();
        new Symbols(source) {
            @Override public Void visitVariable(VariableTree variable, Void unused) {
                if (source.element(getCurrentPath()) instanceof VariableElement element
                        && element.getKind() == ElementKind.LOCAL_VARIABLE) {
                    declared.put(element, getCurrentPath());
                }
                return super.visitVariable(variable, unused);
            }

            @Override public Void visitCompoundAssignment(CompoundAssignmentTree assignment, Void unused) {
                if (assignment.getKind() == Tree.Kind.PLUS_ASSIGNMENT) {
                    inspect(assignment.getVariable(), null);
                }
                return super.visitCompoundAssignment(assignment, unused);
            }

            @Override public Void visitAssignment(AssignmentTree assignment, Void unused) {
                inspect(assignment.getVariable(), new TreePath(getCurrentPath(), assignment.getExpression()));
                return super.visitAssignment(assignment, unused);
            }

            private void inspect(Tree target, TreePath value) {
                Tree loop = JavaLoopContext.repeatingLoop(getCurrentPath());
                if (loop == null) {
                    return;
                }
                var candidate = new TreePath(getCurrentPath(), target);
                var type = source.type(candidate);
                if (type == null || type.getKind() == TypeKind.ERROR) {
                    if (value == null || unwrapped(value).getLeaf().getKind() == Tree.Kind.PLUS) {
                        result.unknown = true;
                    }
                    return;
                }
                if (!type.toString().equals("java.lang.String")
                        || !(source.element(candidate) instanceof VariableElement variable) || !declared.containsKey(variable)) {
                    return;
                }
                if (value == null || additiveUse(unwrapped(value), variable, source)) {
                    candidates.add(new Accumulation(getCurrentPath(), variable, loop, symbol()));
                } else {
                    independentWrites.computeIfAbsent(loop, ignored -> new HashMap<>())
                            .computeIfAbsent(variable, ignored -> new ArrayList<>()).add(getCurrentPath());
                }
            }
        }.scan(source.unit, null);
        report(source, revision, path, result, declared, independentWrites, candidates);
        return result;
    }

    private static void report(JavaSource source, String revision, String path, Check result,
                               Map<VariableElement, TreePath> declared,
                               Map<Tree, Map<VariableElement, List<TreePath>>> independentWrites,
                               List<Accumulation> candidates) {
        for (var candidate : candidates) {
            var variable = candidate.variable;
            if (JavaLoopContext.repeatingLoop(declared.get(variable)) == candidate.loop) {
                continue;
            }
            var writes = independentWrites.getOrDefault(candidate.loop, Map.of()).getOrDefault(variable, List.of());
            if (writes.stream().anyMatch(write -> earlierInSameBlock(write, candidate.update))) {
                continue;
            }
            if (!writes.isEmpty()) {
                result.unknown = true;
                continue;
            }
            String name = variable.getSimpleName().toString();
            result.hits.add(new Hit("loop-string-accumulation:" + candidate.symbol + ":" + name,
                    "循环中使用 String 跨迭代累计",
                    "变量 " + name + " 在重复求值位置基于前一次字符串值进行拼接。",
                    "将 StringBuilder 放在循环外，按相同顺序追加，再生成结果字符串。",
                    Review.evidence(revision, path, source.text, source.start(candidate.update.getLeaf()),
                            source.end(candidate.update.getLeaf()), candidate.symbol)));
        }
    }

    private static boolean earlierInSameBlock(TreePath reset, TreePath update) {
        var resetStatement = reset.getParentPath();
        var updateStatement = update.getParentPath();
        if (resetStatement.getLeaf().getKind() != Tree.Kind.EXPRESSION_STATEMENT
                || updateStatement.getLeaf().getKind() != Tree.Kind.EXPRESSION_STATEMENT) {
            return false;
        }
        var parent = resetStatement.getParentPath().getLeaf();
        return parent == updateStatement.getParentPath().getLeaf() && parent instanceof BlockTree block
                && block.getStatements().indexOf(resetStatement.getLeaf()) < block.getStatements().indexOf(updateStatement.getLeaf());
    }

    private static boolean additiveUse(TreePath expression, VariableElement target, JavaSource source) {
        if (!(expression.getLeaf() instanceof BinaryTree operation) || operation.getKind() != Tree.Kind.PLUS) {
            return false;
        }
        return partUses(new TreePath(expression, operation.getLeftOperand()), target, source)
                || partUses(new TreePath(expression, operation.getRightOperand()), target, source);
    }

    private static boolean partUses(TreePath expression, VariableElement target, JavaSource source) {
        var plain = unwrapped(expression);
        return target.equals(source.element(plain)) || additiveUse(plain, target, source);
    }

    private static TreePath unwrapped(TreePath expression) {
        while (expression.getLeaf() instanceof ParenthesizedTree parentheses) {
            expression = new TreePath(expression, parentheses.getExpression());
        }
        return expression;
    }
}
