package com.procheck.engine;

import com.procheck.engine.Review.*;
import com.sun.source.tree.*;
import com.sun.source.util.TreePathScanner;
import java.util.*;

final class JavaRules {
    private JavaRules() {}

    static abstract class JavaDetector implements Detector {
        @Override public Result scan(Input input) {
            Output out = new Output();
            for (String path : input.paths()) {
                if (!path.endsWith(".java")) continue;
                if (!applicableSource(input, path)) {
                    out.mark(path, "NOT_TRIGGERED", sourceScopeGap());
                    continue;
                }
                try {
                    String previous = input.previousPath(path);
                    var base = applicableSource(input, previous)
                            ? checkRevision(input, input.git().base(), previous) : new Check();
                    var head = checkRevision(input, input.git().head(), path);
                    boolean incomplete = base.unknown || head.unknown;
                    if (!incomplete || !head.hits.isEmpty()) {
                        out.compare(path, base.hits, head.hits);
                    }
                    if (incomplete) {
                        out.mark(path, "NOT_COVERED", coverageGap());
                    }
                } catch (RuntimeException e) {
                    out.mark(path, "ERROR", e.getMessage());
                }
            }
            return out.result();
        }

        private Check checkRevision(Input input, String revision, String path) {
            return input.git().read(revision, path).map(text -> {
                JavaSource source = requiresSymbols() ? new JavaSource(text, path, input, revision) : new JavaSource(text);
                return check(input, source, revision, path);
            }).orElseGet(Check::new);
        }

        boolean requiresSymbols() { return false; }

        boolean applicableSource(Input input, String path) { return true; }

        String sourceScopeGap() { return "源码不在此规则适用范围"; }

        String coverageGap() { return "映射路径或映射声明无法静态确定"; }

        abstract Check check(Input input, JavaSource source, String revision, String path);
    }

    abstract static class AttributedDetector extends JavaDetector {
        @Override boolean requiresSymbols() { return true; }
    }

    static final class Check {
        final List<Hit> hits = new ArrayList<>();
        boolean unknown;
    }

    static class Symbols extends TreePathScanner<Void, Void> {
        final Deque<String> names = new ArrayDeque<>();

        Symbols(JavaSource source) { names.add(source.packageName()); }

        String symbol() { return String.join("/", names); }

        @Override public Void visitClass(ClassTree tree, Void unused) {
            names.addLast(tree.getSimpleName().toString());
            try { return super.visitClass(tree, unused); }
            finally { names.removeLast(); }
        }

        @Override public Void visitMethod(MethodTree tree, Void unused) {
            names.addLast(tree.getName() + "(" + String.join(",", tree.getParameters().stream()
                    .map(p -> p.getType().toString()).toList()) + ")");
            try { return super.visitMethod(tree, unused); }
            finally { names.removeLast(); }
        }
    }

    static final class EmptyCatch extends JavaDetector {
        @Override public String id() { return "java.empty-catch"; }

        @Override Check check(Input input, JavaSource s, String rev, String path) {
            Check result = new Check();
            new Symbols(s) {
                final Map<String, Integer> catchSites = new HashMap<>();

                @Override public Void visitCatch(CatchTree tree, Void unused) {
                    String type = tree.getParameter().getType().toString();
                    String group = symbol() + ":catch:" + type;
                    int position = catchSites.merge(group, 1, Integer::sum);
                    if (tree.getBlock().getStatements().stream().allMatch(t -> t.getKind() == Tree.Kind.EMPTY_STATEMENT)) {
                        result.hits.add(new Hit(group + ":" + position, "空 catch",
                                "catch 块只包含空白、注释或空语句。该检查只判断语句结构。",
                                "加入实际的异常处理语句并复扫。",
                                Review.evidence(rev, path, s.text, s.start(tree), s.end(tree), symbol())));
                    }
                    return super.visitCatch(tree, unused);
                }
            }.scan(s.unit, null);
            return result;
        }
    }

    static final class UtilBoundary extends JavaDetector {
        @Override public String id() { return "java.util-import"; }

        @Override Check check(Input input, JavaSource s, String rev, String path) {
            Check result = new Check();
            List<?> prefixes = (List<?>) input.parameters().getOrDefault("forbiddenPrefixes", List.of());
            for (ImportTree imported : s.unit.getImports()) {
                String name = imported.getQualifiedIdentifier().toString();
                if (imported.isStatic() || name.endsWith(".*")) continue;
                if (prefixes.stream().noneMatch(prefix -> name.startsWith(prefix + "."))) continue;
                result.hits.add(new Hit("import:" + name, "导入共享 Util 内部类型", name,
                        "改用公开入口 " + input.parameters().get("publicEntry"),
                        Review.evidence(rev, path, s.text, s.start(imported), s.end(imported), name)));
            }
            return result;
        }
    }

    static final class Mvc extends JavaDetector {
        private static final String MAPPING_PACKAGE = "org.springframework.web.bind.annotation.";
        private static final Set<String> MAPPINGS = Set.of("RequestMapping", "GetMapping", "PutMapping",
                "PostMapping", "DeleteMapping", "PatchMapping");
        @Override public String id() { return "java.mvc-path"; }

        @Override Check check(Input input, JavaSource s, String rev, String path) {
            Check result = new Check();
            Set<String> imports = new HashSet<>();
            s.unit.getImports().forEach(i -> imports.add(i.getQualifiedIdentifier().toString()));
            new Symbols(s) {
                final Deque<List<Route>> prefixes = new ArrayDeque<>();

                @Override public Void visitClass(ClassTree tree, Void unused) {
                    var found = routes(tree.getModifiers(), imports);
                    prefixes.push(found.isEmpty() ? List.of(new Route(null, "")) : found);
                    try { return super.visitClass(tree, unused); }
                    finally { prefixes.pop(); }
                }

                @Override public Void visitMethod(MethodTree tree, Void unused) {
                    names.addLast(tree.getName() + "(" + String.join(",", tree.getParameters().stream()
                            .map(p -> p.getType().toString()).toList()) + ")");
                    for (Route route : routes(tree.getModifiers(), imports)) {
                        Set<String> seen = new HashSet<>();
                        for (Route prefix : prefixes.peek()) {
                            if (prefix.path == null || route.path == null) {
                                result.unknown = true;
                                continue;
                            }
                            String full = ("/" + prefix.path + "/" + route.path).replaceAll("/+", "/");
                            if (full.endsWith("/") && full.length() > 1) full = full.substring(0, full.length() - 1);
                            if (!full.endsWith(".do") || !seen.add(full)) continue;
                            Evidence method = location(s, rev, path, route.annotation, symbol());
                            Evidence owner = prefix.annotation == null ? null : location(s, rev, path, prefix.annotation, symbol());
                            Change change = input.changes().stream().filter(c -> path.equals(c.path())).findFirst().orElse(null);
                            List<Evidence> causes = new ArrayList<>();
                            if (changed(change, method)) causes.add(method);
                            if (owner != null && changed(change, owner)) causes.add(owner);
                            Evidence primary = owner != null && !changed(change, method) && changed(change, owner) ? owner : method;
                            result.hits.add(new Hit(symbol() + ":" + full, "MVC 路由使用 .do 后缀", full,
                                    "移除最终路径末段的 .do 后缀并复扫。", List.of(primary), causes,
                                    null, null, Map.of("route", full)));
                        }
                    }
                    names.removeLast();
                    return super.visitMethod(tree, unused);
                }
            }.scan(s.unit, null);
            return result;
        }

        private record Route(AnnotationTree annotation, String path) {}

        private static List<Route> routes(ModifiersTree modifiers, Set<String> imports) {
            List<Route> result = new ArrayList<>();
            for (AnnotationTree annotation : modifiers.getAnnotations()) {
                String name = annotation.getAnnotationType().toString();
                boolean supported = name.startsWith(MAPPING_PACKAGE) && MAPPINGS.contains(name.substring(MAPPING_PACKAGE.length()));
                supported |= MAPPINGS.contains(name) && (imports.contains(MAPPING_PACKAGE + name) || imports.contains(MAPPING_PACKAGE + "*"));
                if (!supported) continue;
                List<ExpressionTree> values = new ArrayList<>();
                for (ExpressionTree argument : annotation.getArguments()) {
                    if (argument instanceof AssignmentTree assign) {
                        if (Set.of("path", "value").contains(assign.getVariable().toString())) values.add(assign.getExpression());
                    } else values.add(argument);
                }
                if (values.isEmpty()) result.add(new Route(annotation, ""));
                for (ExpressionTree value : values) {
                    if (value instanceof NewArrayTree array && array.getInitializers() != null) {
                        if (array.getInitializers().isEmpty()) result.add(new Route(annotation, ""));
                        for (ExpressionTree element : array.getInitializers()) result.add(new Route(annotation, literal(element)));
                    } else result.add(new Route(annotation, literal(value)));
                }
            }
            return result;
        }

        private static String literal(ExpressionTree expression) {
            if (expression instanceof LiteralTree literal && literal.getValue() instanceof String s) {
                return s.contains("${") || s.contains("#{") ? null : s;
            }
            if (expression instanceof ParenthesizedTree parentheses) return literal(parentheses.getExpression());
            if (expression instanceof BinaryTree binary && binary.getKind() == Tree.Kind.PLUS) {
                String left = literal(binary.getLeftOperand());
                String right = literal(binary.getRightOperand());
                return left == null || right == null ? null : left + right;
            }
            return null;
        }

        private static Evidence location(JavaSource s, String rev, String path, Tree t, String symbol) {
            return Review.evidence(rev, path, s.text, s.start(t), s.end(t), symbol);
        }

        private static boolean changed(Change change, Evidence evidence) {
            return change != null && change.lines().stream().anyMatch(l -> l >= evidence.startLine() && l <= evidence.endLine());
        }
    }
}
