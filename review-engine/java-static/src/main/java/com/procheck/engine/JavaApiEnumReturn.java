package com.procheck.engine;

import com.procheck.engine.Review.Evidence;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.procheck.engine.Review.Output;
import com.procheck.engine.Review.Result;
import com.sun.source.tree.MethodTree;
import com.sun.source.util.TreePathScanner;

import javax.lang.model.element.Element;
import javax.lang.model.element.ElementKind;
import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.Modifier;
import javax.lang.model.element.TypeElement;
import javax.lang.model.type.ArrayType;
import javax.lang.model.type.DeclaredType;
import javax.lang.model.type.ExecutableType;
import javax.lang.model.type.IntersectionType;
import javax.lang.model.type.TypeKind;
import javax.lang.model.type.TypeMirror;
import javax.lang.model.type.TypeVariable;
import javax.lang.model.type.WildcardType;
import java.beans.Introspector;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/** 从已登记的公开方法出发，比较固定提交中的返回类型图。 */
public final class JavaApiEnumReturn implements Review.Detector {
    public static final String HIT_PREFIX = "api-enum-return:";
    private static final String IDENTIFIER = "[\\p{javaJavaIdentifierStart}][\\p{javaJavaIdentifierPart}]*";
    private static final String QUALIFIED = IDENTIFIER + "(?:\\." + IDENTIFIER + ")*";
    private static final String PARAMETER = QUALIFIED + "(?:\\[\\])*";
    private static final Pattern TARGET = Pattern.compile(QUALIFIED + "#" + IDENTIFIER + "\\((?:" + PARAMETER
            + "(?:," + PARAMETER + ")*)?\\)");

    public static boolean validTarget(String target) {
        return target != null && target.length() <= 512 && TARGET.matcher(target).matches();
    }

    @Override public String id() { return "java.api-enum-return"; }

    @Override public Result scan(Input input) {
        var out = new Output();
        String path = (String) input.parameters().get("evidenceSubject");
        String target = (String) input.parameters().get("evidenceTarget");
        if (input.paths().stream().noneMatch(p -> p.endsWith(".java"))) {
            return out.result();
        }
        try {
            var before = inspect(input, input.git().base(), input.previousPath(path), target);
            var after = inspect(input, input.git().head(), path, target);
            if (after.method != null && !after.enums.isEmpty()) {
                var hit = after.hit(target);
                out.raw.add(hit);
                if (before.complete() && !before.enums.keySet().containsAll(after.enums.keySet())) {
                    out.added.add(hit);
                } else if (!before.complete()) {
                    out.mark(path, "NOT_COVERED", "基准返回类型图不完整，无法确定是存量还是新增", "sourceBaseline");
                }
                out.mark(path, "HIT", "公开方法的返回类型图包含枚举");
            } else if (after.complete() && after.method != null) {
                out.mark(path, "PASS", "可解析的公开方法返回类型图中未发现枚举");
            }
            if (!after.complete() || after.method == null) {
                out.mark(path, "NOT_COVERED", after.method == null ? "固定待审提交未找到登记的公开方法"
                        : "返回图存在未解析的类型或超过遍历范围：" + String.join("、", after.gaps.stream().limit(6).toList()));
            }
        } catch (IllegalArgumentException e) {
            out.mark(path, "ERROR", e.getMessage());
        }
        return out.result();
    }

    private static Graph inspect(Input input, String revision, String path, String target) {
        var graph = new Graph(input, revision);
        input.git().read(revision, path).ifPresent(contents -> {
            var source = new JavaSource(contents, path, input, revision);
            new TreePathScanner<Void, Void>() {
                @Override public Void visitMethod(MethodTree method, Void unused) {
                    if (method.getReturnType() != null && source.element(getCurrentPath()) instanceof ExecutableElement api
                            && api.getEnclosingElement() instanceof TypeElement owner && publicApi(api, owner)
                            && signature(source, owner, api).equals(target)) {
                        graph.method = Review.evidence(revision, path, source.text, source.start(method.getReturnType()),
                                source.end(method.getReturnType()), target);
                        graph.walk(source, api.getReturnType(), "return", 0, List.of());
                    }
                    return super.visitMethod(method, unused);
                }
            }.scan(source.unit, null);
        });
        return graph;
    }

    private static String signature(JavaSource source, TypeElement owner, ExecutableElement api) {
        return owner.getQualifiedName() + "#" + api.getSimpleName() + "(" + String.join(",", api.getParameters().stream()
                .map(parameter -> source.types.erasure(parameter.asType()).toString()).toList()) + ")";
    }

    private static boolean publicApi(ExecutableElement method, TypeElement owner) {
        if (!method.getModifiers().contains(Modifier.PUBLIC) || owner.getQualifiedName().isEmpty()) {
            return false;
        }
        for (Element scope = owner; scope instanceof TypeElement; scope = scope.getEnclosingElement()) {
            if (!scope.getModifiers().contains(Modifier.PUBLIC)) {
                return false;
            }
        }
        return true;
    }

    private static final class Graph {
        private final Input input;
        private final String revision;
        private final Map<String, List<Evidence>> enums = new LinkedHashMap<>();
        private final Set<String> active = new HashSet<>();
        private final Set<String> gaps = new LinkedHashSet<>();
        private Evidence method;
        private int visits;

        Graph(Input input, String revision) {
            this.input = input;
            this.revision = revision;
        }

        boolean complete() { return gaps.isEmpty(); }

        private void walk(JavaSource source, TypeMirror type, String route, int depth, List<Evidence> locations) {
            if (depth > 24 || ++visits > 512) {
                gaps.add("类型图展开上限");
                return;
            }
            if (!active.add(type.toString())) {
                return;
            }
            try {
                switch (type.getKind()) {
                    case ARRAY -> walk(source, ((ArrayType) type).getComponentType(), route + "[]", depth + 1, locations);
                    case DECLARED -> declared(source, (DeclaredType) type, route, depth, locations);
                    case TYPEVAR -> walk(source, ((TypeVariable) type).getUpperBound(), route, depth + 1, locations);
                    case WILDCARD -> wildcard(source, (WildcardType) type, route, depth, locations);
                    case INTERSECTION -> ((IntersectionType) type).getBounds().forEach(bound ->
                            walk(source, bound, route, depth + 1, locations));
                    case ERROR -> gaps.add(type.toString());
                    default -> { }
                }
            } finally {
                active.remove(type.toString());
            }
        }

        private void wildcard(JavaSource source, WildcardType type, String route, int depth, List<Evidence> locations) {
            var bound = type.getExtendsBound() == null ? type.getSuperBound() : type.getExtendsBound();
            if (bound == null || type.getSuperBound() != null) {
                gaps.add("未确定的通配符 " + route);
            }
            if (bound != null) {
                walk(source, bound, route, depth + 1, locations);
            }
        }

        private void declared(JavaSource source, DeclaredType type, String route, int depth, List<Evidence> locations) {
            var memberType = (TypeElement) type.asElement();
            String name = memberType.getQualifiedName().toString();
            if (memberType.getKind() == ElementKind.ENUM) {
                enums.putIfAbsent(route + " → " + name, withLocation(source, locations, memberType, name));
                return;
            }
            var arguments = type.getTypeArguments();
            if (arguments.isEmpty() && !memberType.getTypeParameters().isEmpty() || name.equals("java.lang.Object")) {
                gaps.add(name + " 的返回值类型未确定");
            }
            for (int i = 0; i < arguments.size(); i++) {
                walk(source, arguments.get(i), route + "<" + (i + 1) + ">", depth + 1, locations);
            }
            if (name.startsWith("java.") || name.startsWith("javax.")) {
                return;
            }
            if (source.declaration(memberType) == null) {
                gaps.add(name);
                return;
            }
            for (Element member : memberType.getEnclosedElements()) {
                if (member.getModifiers().contains(Modifier.STATIC)) {
                    continue;
                }
                if (member.getKind() == ElementKind.FIELD && !member.getModifiers().contains(Modifier.TRANSIENT)) {
                    String property = route + "." + member.getSimpleName();
                    walk(source, source.types.asMemberOf(type, member), property, depth + 1,
                            withLocation(source, locations, member, property));
                } else if (member instanceof ExecutableElement getter && getter.getModifiers().contains(Modifier.PUBLIC)) {
                    String property = getter(getter);
                    if (property != null) {
                        TypeMirror returned = ((ExecutableType) source.types.asMemberOf(type, getter)).getReturnType();
                        walk(source, returned, route + "." + property, depth + 1, withLocation(source, locations, member, property));
                    }
                }
            }
            for (TypeMirror parent : source.types.directSupertypes(type)) {
                if (!parent.toString().equals("java.lang.Object") && !parent.toString().equals("java.lang.Record")) {
                    walk(source, parent, route, depth + 1, locations);
                }
            }
        }

        private static String getter(ExecutableElement getter) {
            String name = getter.getSimpleName().toString();
            if (getter.getKind() != ElementKind.METHOD || !getter.getParameters().isEmpty()
                    || getter.getReturnType().getKind() == TypeKind.VOID) {
                return null;
            }
            if (name.startsWith("get") && name.length() > 3 && Character.isUpperCase(name.charAt(3))) {
                return Introspector.decapitalize(name.substring(3));
            }
            return null;
        }

        private List<Evidence> withLocation(JavaSource source, List<Evidence> current, Element element, String symbol) {
            var declaration = source.declaration(element);
            if (declaration == null) {
                return current;
            }
            var unit = declaration.getCompilationUnit();
            var uri = unit.getSourceFile().toUri();
            if (!"snapshot".equals(uri.getScheme())) {
                return current;
            }
            String path = uri.getPath().substring(1);
            var contents = input.git().read(revision, path);
            long start = source.positions.getStartPosition(unit, declaration.getLeaf());
            if (contents.isEmpty() || start < 0) {
                return current;
            }
            long end = source.positions.getEndPosition(unit, declaration.getLeaf());
            String text = Review.normalize(contents.get());
            var result = new ArrayList<>(current);
            result.add(Review.evidence(revision, path, text, line(text, start), line(text, Math.max(start, end - 1)), symbol));
            return result;
        }

        private static int line(String text, long offset) {
            return 1 + (int) text.substring(0, (int) Math.min(text.length(), offset)).chars().filter(c -> c == '\n').count();
        }

        private Hit hit(String target) {
            var locations = new LinkedHashSet<Evidence>();
            locations.add(method);
            enums.values().forEach(locations::addAll);
            return new Hit(HIT_PREFIX + target, "二方库公开返回值包含枚举", "发现返回路径 " + enums.keySet().stream().limit(12).toList(),
                    "返回兼容的表示并验证旧消费者读取新响应。", List.copyOf(locations), List.copyOf(locations), null, null,
                    Map.of("enumReturnPaths", enums.keySet().stream().limit(32).toList()));
        }
    }
}
