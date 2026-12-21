package com.procheck.engine;

import com.sun.source.tree.CatchTree;
import com.sun.source.tree.Tree;

import java.util.HashMap;
import java.util.Optional;

/** 空 catch 与人工评审使用同一个语法位置和稳定标识。 */
public final class JavaCatchSites {
    private JavaCatchSites() {}

    public record Site(boolean empty, Review.Evidence location) {}

    @FunctionalInterface
    interface Visitor {
        void visit(CatchTree tree, String key, String symbol, boolean empty);
    }

    static void inspect(JavaSource source, Visitor visitor) {
        new JavaRules.Symbols(source) {
            private final HashMap<String, Integer> positions = new HashMap<>();

            @Override public Void visitCatch(CatchTree tree, Void unused) {
                String group = symbol() + ":catch:" + tree.getParameter().getType();
                int position = positions.merge(group, 1, Integer::sum);
                boolean empty = tree.getBlock().getStatements().stream().allMatch(t -> t.getKind() == Tree.Kind.EMPTY_STATEMENT);
                visitor.visit(tree, group + ":" + position, symbol(), empty);
                return super.visitCatch(tree, unused);
            }
        }.scan(source.unit, null);
    }

    public static Optional<Site> find(String revision, String path, String text, String target) {
        if (!path.endsWith(".java")) {
            return Optional.empty();
        }
        var source = new JavaSource(text);
        var matches = new java.util.ArrayList<Site>();
        inspect(source, (tree, key, symbol, empty) -> {
            if (key.equals(target)) {
                matches.add(new Site(empty, Review.evidence(revision, path, source.text, source.start(tree), source.end(tree), key)));
            }
        });
        return matches.size() == 1 ? Optional.of(matches.get(0)) : Optional.empty();
    }
}
