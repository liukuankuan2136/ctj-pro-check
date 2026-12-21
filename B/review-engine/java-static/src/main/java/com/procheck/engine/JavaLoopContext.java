package com.procheck.engine;

import com.sun.source.tree.ClassTree;
import com.sun.source.tree.DoWhileLoopTree;
import com.sun.source.tree.EnhancedForLoopTree;
import com.sun.source.tree.ForLoopTree;
import com.sun.source.tree.LambdaExpressionTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.WhileLoopTree;
import com.sun.source.util.TreePath;

final class JavaLoopContext {
    private JavaLoopContext() {}

    /** 返回包含重复求值位置的最近循环，不把初始化、迭代对象和独立 lambda 算进去。 */
    static Tree repeatingLoop(TreePath operation) {
        Tree child = operation.getLeaf();
        for (var parent = operation.getParentPath(); parent != null; parent = parent.getParentPath()) {
            Tree scope = parent.getLeaf();
            if (scope instanceof ClassTree || scope instanceof LambdaExpressionTree) {
                return null;
            }
            if (scope instanceof ForLoopTree loop && (loop.getStatement() == child || loop.getCondition() == child
                    || loop.getUpdate().contains(child))
                    || scope instanceof EnhancedForLoopTree enhanced && enhanced.getStatement() == child
                    || scope instanceof WhileLoopTree || scope instanceof DoWhileLoopTree) {
                return scope;
            }
            child = scope;
        }
        return null;
    }
}
