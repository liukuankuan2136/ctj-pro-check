package com.procheck.engine;

import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.JavaDetector;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Evidence;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.ClassTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.tree.VariableTree;

import javax.lang.model.element.Modifier;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

final class JavaMethodOrder {
    private JavaMethodOrder() {}

    record Cluster(String name, List<MethodTree> methods) {
        MethodTree first() { return methods.get(0); }
    }

    abstract static class ClassMethodDetector extends JavaDetector {
        @Override final Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            new Symbols(source) {
                @Override public Void visitClass(ClassTree tree, Void unused) {
                    String owner = symbol() + "/" + tree.getSimpleName();
                    inspect(tree, clusters(tree), source, revision, path, owner, result);
                    return super.visitClass(tree, unused);
                }
            }.scan(source.unit, null);
            return result;
        }

        abstract void inspect(ClassTree owner, List<Cluster> clusters, JavaSource source, String revision,
                              String path, String symbol, Check result);
    }

    static final class OverloadGrouping extends ClassMethodDetector {
        @Override public String id() { return "java.overload-grouping"; }

        @Override void inspect(ClassTree owner, List<Cluster> clusters, JavaSource source, String revision,
                               String path, String symbol, Check result) {
            var seen = new HashMap<String, Cluster>();
            for (int index = 0; index < clusters.size(); index++) {
                Cluster current = clusters.get(index);
                Cluster earlier = seen.putIfAbsent(current.name(), current);
                if (earlier == null) {
                    continue;
                }
                var opening = location(earlier, source, revision, path, symbol);
                var split = location(current, source, revision, path, symbol);
                var separator = location(clusters.get(index - 1), source, revision, path, symbol);
                String name = current.name().equals("<init>") ? owner.getSimpleName().toString() : current.name();
                result.hits.add(new Hit("overload-order:" + symbol + ":" + current.name(),
                        "同名方法或构造器未相邻", name + " 的声明之间有其他方法。",
                        "将同名声明相邻摆放，保留各签名的职责和文档。",
                        List.of(split, opening), List.of(split, separator), null, null,
                        Map.of("declaredName", name)));
            }
        }
    }

    static final class ReadingOrder extends ClassMethodDetector {
        @Override public String id() { return "java.method-reading-order"; }

        @Override void inspect(ClassTree owner, List<Cluster> clusters, JavaSource source, String revision,
                               String path, String symbol, Check result) {
            Set<String> fields = owner.getMembers().stream().filter(VariableTree.class::isInstance)
                    .map(member -> ((VariableTree) member).getName().toString()).collect(Collectors.toSet());
            var names = new HashSet<String>();
            Set<String> separated = clusters.stream().map(Cluster::name).filter(name -> !names.add(name))
                    .collect(Collectors.toSet());
            Cluster latestCategory = null;
            int highest = -1;
            for (Cluster cluster : clusters) {
                if (cluster.name().equals("<init>") || separated.contains(cluster.name())) {
                    continue;
                }
                int rank = cluster.methods().stream().mapToInt(method -> rank(method, fields))
                        .filter(value -> value >= 0).min().orElse(-1);
                if (rank < 0) {
                    continue;
                }
                if (rank < highest) {
                    var previous = location(latestCategory, source, revision, path, symbol);
                    var current = location(cluster, source, revision, path, symbol);
                    result.hits.add(new Hit("method-order:" + symbol + ":" + cluster.name(),
                            "类内方法的摆放顺序不一致", cluster.name() + " 位于应当靠后的方法组之后。",
                            "按公开或受保护方法、私有方法、属性读写方法的顺序调整，同名组保持相邻。",
                            List.of(current, previous), List.of(current, previous), null, null, Map.of()));
                } else if (rank > highest) {
                    highest = rank;
                    latestCategory = cluster;
                }
            }
        }

        private static int rank(MethodTree method, Set<String> fields) {
            if (isAccessor(method, fields)) {
                return 2;
            }
            var modifiers = method.getModifiers().getFlags();
            if (modifiers.contains(Modifier.PRIVATE)) {
                return 1;
            }
            return modifiers.contains(Modifier.PUBLIC) || modifiers.contains(Modifier.PROTECTED) ? 0 : -1;
        }

        private static boolean isAccessor(MethodTree method, Set<String> fields) {
            String name = method.getName().toString();
            String type = method.getReturnType() == null ? "void" : method.getReturnType().toString();
            int arity = method.getParameters().size();
            if (name.startsWith("is") && arity == 0 && "boolean".equals(type)) {
                return propertyExists(name.substring(2), fields);
            }
            if (name.startsWith("get") && arity == 0 && !"void".equals(type)) {
                return propertyExists(name.substring(3), fields);
            }
            return name.startsWith("set") && arity == 1 && "void".equals(type)
                    && propertyExists(name.substring(3), fields);
        }

        private static boolean propertyExists(String suffix, Set<String> fields) {
            if (suffix.isEmpty() || !Character.isUpperCase(suffix.codePointAt(0))) {
                return false;
            }
            if (suffix.length() > 1 && Character.isUpperCase(suffix.charAt(1))) {
                return fields.contains(suffix);
            }
            int first = suffix.codePointAt(0);
            String field = new String(Character.toChars(Character.toLowerCase(first)))
                    + suffix.substring(Character.charCount(first));
            return fields.contains(field);
        }
    }

    private static List<Cluster> clusters(ClassTree owner) {
        var result = new ArrayList<Cluster>();
        for (var member : owner.getMembers()) {
            if (member instanceof MethodTree method) {
                String name = method.getName().toString();
                if (result.isEmpty() || !result.get(result.size() - 1).name().equals(name)) {
                    result.add(new Cluster(name, new ArrayList<>()));
                }
                result.get(result.size() - 1).methods().add(method);
            }
        }
        return result;
    }

    private static Evidence location(Cluster cluster, JavaSource source, String revision, String path, String owner) {
        int line = source.start(cluster.first());
        return Review.evidence(revision, path, source.text, line, line, owner);
    }
}
