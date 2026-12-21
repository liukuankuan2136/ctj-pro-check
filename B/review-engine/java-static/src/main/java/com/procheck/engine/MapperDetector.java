package com.procheck.engine;

import com.procheck.engine.Review.*;
import com.sun.source.tree.*;
import java.util.*;

final class MapperDetector implements Detector {
    private static final Set<String> STATEMENTS = Set.of("select", "insert", "update", "delete");
    @Override public String id() { return "java.mybatis-mapper"; }

    @Override public Result scan(Input input) {
        Output out = new Output();
        Set<String> files = new LinkedHashSet<>(input.paths());
        if (input.changes().stream().anyMatch(c -> c.path().endsWith(".java"))) {
            for (String path : input.git().paths(input.git().head())) if (input.owns(path)) files.add(path);
        }
        for (String path : files) {
            if (!path.endsWith(".xml")) continue;
            try {
                String oldPath = input.previousPath(path);
                var base = check(input, input.git().base(), oldPath);
                var head = check(input, input.git().head(), path);
                if (!base.mapper && !head.mapper && !input.followUpPaths().contains(path)) continue;
                out.compare(path, base.hits, head.hits);
                if (base.gap != null || head.gap != null) {
                    out.mark(path, "NOT_COVERED", head.gap != null ? head.gap : base.gap);
                }
            } catch (RuntimeException e) {
                out.mark(path, "ERROR", e.getMessage());
            }
        }
        return out.result();
    }

    private record Check(boolean mapper, String gap, List<Hit> hits) {}
    private Check check(Input input, String revision, String path) {
        Optional<String> content = input.git().read(revision, path);
        if (content.isEmpty()) return new Check(false, null, List.of());
        Xml.Node root = Xml.parse(content.get());
        if (!root.name.equals("mapper")) return new Check(false, null, List.of());
        String namespace = root.attributes.getOrDefault("namespace", "");
        if (!namespace.matches("(?:[\\p{javaJavaIdentifierStart}][\\p{javaJavaIdentifierPart}]*\\.)*[\\p{javaJavaIdentifierStart}][\\p{javaJavaIdentifierPart}]*")) {
            return new Check(true, "Mapper namespace 缺失或动态绑定", List.of());
        }
        String suffix = namespace.replace('.', '/') + ".java";
        List<String> sourcePaths = input.git().paths(revision).stream().filter(input::owns)
                .filter(p -> p.equals(suffix) || p.endsWith("/" + suffix)).toList();
        if (sourcePaths.size() != 1) return new Check(true, "无法唯一定位接口 " + namespace, List.of());
        String javaPath = sourcePaths.get(0);
        JavaSource java = new JavaSource(input.git().read(revision, javaPath).orElseThrow());
        var declaration = java.unit.getTypeDecls().stream().filter(t -> t instanceof ClassTree)
                .map(t -> (ClassTree) t)
                .filter(t -> (java.packageName().isEmpty() ? "" : java.packageName() + ".")
                        .concat(t.getSimpleName().toString()).equals(namespace)).findFirst();
        if (declaration.isEmpty() || declaration.get().getKind() != Tree.Kind.INTERFACE) {
            return new Check(true, "未确定接口绑定 " + namespace, List.of());
        }
        ClassTree type = declaration.get();
        Set<String> methods = new HashSet<>();
        for (Tree member : type.getMembers()) if (member instanceof MethodTree method) methods.add(method.getName().toString());
        String gap = null;
        List<Hit> hits = new ArrayList<>();
        for (Xml.Node statement : root.children) {
            if (!STATEMENTS.contains(statement.name)) continue;
            String id = statement.attributes.getOrDefault("id", "");
            if (id.isBlank() || id.contains("${") || id.contains("#{")) {
                gap = "Mapper 语句 ID 缺失或由表达式生成";
                continue;
            }
            if (methods.contains(id)) continue;
            if (!type.getImplementsClause().isEmpty()) {
                gap = "接口继承可能提供语句对应的方法";
                continue;
            }
            int idLine = statement.attributeLine("id");
            int namespaceLine = root.attributeLine("namespace");
            Evidence xml = Review.evidence(revision, path, content.get(), idLine, idLine, namespace + "#" + id);
            Evidence api = Review.evidence(revision, javaPath, java.text, java.start(type), java.start(type), namespace);
            boolean namespaceChanged = changed(input, path, namespaceLine, namespaceLine);
            boolean xmlChanged = changed(input, path, idLine, idLine) || namespaceChanged;
            Evidence xmlCause = namespaceChanged
                    ? Review.evidence(revision, path, content.get(), namespaceLine, namespaceLine, namespace) : xml;
            List<Evidence> causes = xmlChanged ? List.of(xmlCause) : List.of();
            List<Evidence> evidence = new ArrayList<>(List.of(xmlChanged ? xmlCause : xml, api));
            if (!xmlChanged && revision.equals(input.git().head())) {
                String previous = input.previousPath(javaPath);
                input.git().read(input.git().base(), previous).ifPresent(old -> {
                    JavaSource oldJava = new JavaSource(old);
                    for (Tree oldType : oldJava.unit.getTypeDecls()) if (oldType instanceof ClassTree oldClass) {
                        for (Tree member : oldClass.getMembers()) if (member instanceof MethodTree method && method.getName().contentEquals(id)) {
                            evidence.add(0, Review.evidence(input.git().base(), previous, oldJava.text, oldJava.start(method),
                                    oldJava.end(method), namespace + "#" + id));
                        }
                    }
                });
            }
            hits.add(new Hit(namespace + "#" + id, "MyBatis Mapper 语句不匹配",
                    namespace + " 没有对应方法 " + id, "使 XML 的语句 ID 和接口方法一致。",
                    evidence, causes, null, null, Map.of("namespace", namespace, "statementId", id, "subjectPath", path)));
        }
        return new Check(true, gap, hits);
    }

    private boolean changed(Input input, String path, int start, int end) {
        return input.changes().stream().filter(c -> path.equals(c.path()))
                .anyMatch(c -> c.lines().stream().anyMatch(line -> line >= start && line <= end));
    }
}
