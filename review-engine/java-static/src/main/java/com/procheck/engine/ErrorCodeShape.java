package com.procheck.engine;

import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Detector;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.procheck.engine.Review.Output;
import com.procheck.engine.Review.Result;
import com.sun.source.tree.BinaryTree;
import com.sun.source.tree.ClassTree;
import com.sun.source.tree.LiteralTree;
import com.sun.source.tree.NewClassTree;
import com.sun.source.tree.ParenthesizedTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.VariableTree;
import com.sun.source.util.TreePath;

import javax.lang.model.element.ElementKind;
import javax.lang.model.element.VariableElement;
import javax.lang.model.type.TypeKind;
import javax.xml.XMLConstants;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.regex.Pattern;

final class ErrorCodeShape implements Detector {
    private static final String XS = XMLConstants.W3C_XML_SCHEMA_NS_URI;
    private static final Set<String> STRING_TYPES = Set.of("string", "normalizedString", "token");
    private static final Set<String> NON_STRING_TYPES = Set.of("boolean", "integer", "int", "long",
            "short", "byte", "unsignedInt", "unsignedLong", "decimal", "double", "float");
    private static final Pattern NUMBER = Pattern.compile("[0-9]{4}");

    @Override public String id() { return "error-code.shape"; }

    @Override public Result scan(Input input) {
        var output = new Output();
        var selected = values(input, "registryPaths");
        var prefixes = new HashSet<>(Set.of("A", "B", "C"));
        prefixes.addAll(values(input, "additionalSourcePrefixes"));
        for (String path : input.paths()) {
            String previous = input.previousPath(path);
            if (!selected.contains(path)) {
                if (selected.contains(previous)) {
                    output.mark(path, "NOT_COVERED", "错误码来源已移动到发布范围之外");
                }
                continue;
            }
            try {
                var before = check(input, input.git().base(), previous, prefixes);
                var after = check(input, input.git().head(), path, prefixes);
                // 比较基准不完整时，保留本次原始发现，避免把无法确认的存量问题派成新增。
                if ((!before.unknown && !after.unknown) || !after.hits.isEmpty()) {
                    output.compare(path, before.unknown ? after.hits : before.hits, after.hits);
                }
                if (before.unknown || after.unknown) {
                    output.mark(path, "NOT_COVERED", "无法静态确定已登记的错误码类型、值或 schema 约束");
                }
            } catch (RuntimeException e) {
                output.mark(path, "ERROR", e.getMessage());
            }
        }
        return output.result();
    }

    private Check check(Input input, String revision, String path, Set<String> prefixes) {
        var check = new Check();
        var text = input.git().read(revision, path);
        if (text.isEmpty()) {
            check.unknown = input.git().paths(revision).contains(path);
            return check;
        }
        String source = Review.normalize(text.get());
        if (path.endsWith(".java")) {
            inspectJava(input, revision, path, source, prefixes, check);
        } else {
            inspectMarkup(input, revision, path, source, prefixes, check);
        }
        return check;
    }

    private void inspectJava(Input input, String revision, String path, String text,
                             Set<String> prefixes, Check check) {
        var source = new JavaSource(text, path, input, revision);
        var enums = values(input, "javaEnumNames");
        var matched = new HashSet<String>();
        new Symbols(source) {
            @Override public Void visitClass(ClassTree tree, Void unused) {
                if (tree.getKind() == Tree.Kind.ENUM) {
                    String enumName = (symbol() + "/" + tree.getSimpleName()).replace('/', '.').replaceFirst("^\\.", "");
                    if (enums.isEmpty() || enums.contains(enumName)) {
                        matched.add(enumName);
                    }
                }
                return super.visitClass(tree, unused);
            }

            @Override public Void visitVariable(VariableTree tree, Void unused) {
                var declaration = getCurrentPath();
                var parent = declaration.getParentPath();
                if (parent.getLeaf() instanceof ClassTree owner && owner.getKind() == Tree.Kind.ENUM
                        && source.element(declaration) instanceof VariableElement variable
                        && variable.getKind() == ElementKind.ENUM_CONSTANT) {
                    String enumName = symbol().replace('/', '.').replaceFirst("^\\.", "");
                    if (matched.contains(enumName)) {
                        inspect(tree, declaration, enumName);
                    }
                }
                return super.visitVariable(tree, unused);
            }

            private void inspect(VariableTree tree, TreePath parent, String enumName) {
                if (!(tree.getInitializer() instanceof NewClassTree init) || init.getArguments().isEmpty()) {
                    check.unknown = true;
                    return;
                }
                var argument = init.getArguments().get(0);
                var node = new TreePath(new TreePath(parent, init), argument);
                var value = constant(source, node);
                if (value == null && !(argument instanceof LiteralTree)) {
                    var type = source.type(node);
                    if (type == null || !type.getKind().isPrimitive() && type.getKind() != TypeKind.NULL) {
                        check.unknown = true;
                        return;
                    }
                    value = NonString.CODE;
                }
                String key = enumName + "#" + tree.getName();
                inspectValue(check, revision, path, source.text, key, source.start(argument), value, prefixes);
            }
        }.scan(source.unit, null);
        if (matched.isEmpty()) {
            check.unknown = true;
        }
    }

    private static Object constant(JavaSource source, TreePath path) {
        Tree tree = path.getLeaf();
        if (tree instanceof LiteralTree literal) {
            return literal.getValue();
        }
        if (tree instanceof ParenthesizedTree group) {
            return constant(source, new TreePath(path, group.getExpression()));
        }
        if (tree instanceof BinaryTree binary && tree.getKind() == Tree.Kind.PLUS) {
            Object left = constant(source, new TreePath(path, binary.getLeftOperand()));
            Object right = constant(source, new TreePath(path, binary.getRightOperand()));
            if (left != null && right != null && (left instanceof String || right instanceof String)) {
                return left.toString() + right;
            }
        }
        if (source.element(path) instanceof VariableElement variable) {
            return variable.getConstantValue();
        }
        return null;
    }

    private void inspectMarkup(Input input, String revision, String path, String text,
                               Set<String> prefixes, Check check) {
        var root = Xml.parse(text);
        if (root.name.equals("error-codes") && root.namespace.isEmpty()) {
            for (var entry : root.children) {
                String key = entry.attributes.get("id");
                String type = entry.attributes.getOrDefault("type", "string");
                if (!entry.name.equals("code") || !entry.namespace.isEmpty() || key == null || key.isBlank() || !entry.children.isEmpty()
                        || !STRING_TYPES.contains(type) && !NON_STRING_TYPES.contains(type)) {
                    check.unknown = true;
                    continue;
                }
                Object value = STRING_TYPES.contains(type)
                        ? entry.attributes.getOrDefault("value", entry.text.toString().strip()) : NonString.CODE;
                inspectValue(check, revision, path, text, key, entry.attributeLine("value"), value, prefixes);
            }
        } else if (root.name.equals("schema") && root.namespace.equals(XS)) {
            var names = values(input, "schemaTypeNames");
            var types = root.children("simpleType").stream().filter(type -> type.namespace.equals(XS)
                    && (names.isEmpty() || names.contains(type.attributes.get("name")))).toList();
            if (types.isEmpty()) {
                check.unknown = true;
            }
            for (var type : types) {
                inspectSchemaType(check, revision, path, text, type, prefixes);
            }
        } else {
            check.unknown = true;
        }
    }

    private void inspectSchemaType(Check check, String revision, String path, String text,
                                   Xml.Node type, Set<String> prefixes) {
        var restriction = type.child("restriction").filter(node -> node.namespace.equals(XS)).orElse(null);
        if (restriction == null || restriction.attributes.get("base") == null) {
            check.unknown = true;
            return;
        }
        String base = restriction.attributes.get("base");
        int separator = base.indexOf(':');
        String namespace = restriction.namespaceFor(separator < 0 ? "" : base.substring(0, separator));
        String localName = base.substring(separator + 1);
        var candidates = restriction.children("enumeration").stream().filter(node -> node.namespace.equals(XS)).toList();
        if (!XS.equals(namespace) || !STRING_TYPES.contains(localName) && !NON_STRING_TYPES.contains(localName)
                || candidates.isEmpty()) {
            check.unknown = true;
            return;
        }
        for (var candidate : candidates) {
            String literal = candidate.attributes.get("value");
            if (literal == null) {
                check.unknown = true;
                continue;
            }
            String key = type.attributes.getOrDefault("name", "") + "#" + literal;
            Object value = STRING_TYPES.contains(localName) ? literal : NonString.CODE;
            inspectValue(check, revision, path, text, key, candidate.attributeLine("value"), value, prefixes);
        }
    }

    private enum NonString { CODE }

    private static void inspectValue(Check check, String revision, String path, String text, String key, int line,
                                     Object value, Set<String> prefixes) {
        String reason;
        if (!(value instanceof String code)) {
            reason = "错误码需要使用字符串类型。";
        } else if (code.equals("00000") || code.length() == 5 && prefixes.contains(code.substring(0, 1))
                && NUMBER.matcher(code.substring(1)).matches() && !code.endsWith("0000")) {
            return;
        } else {
            reason = "错误码需要登记的来源字母和 0001 至 9999 的四位 ASCII 数字。成功码 00000 为特例。";
        }
        var location = Review.evidence(revision, path, text, line, line, key);
        check.hits.add(new Hit("error-code:" + key, "错误码类型或形态不合规", reason,
                "保留字符串类型，核对来源登记及四位编号。", location));
    }

    @SuppressWarnings("unchecked")
    private static List<String> values(Input input, String key) {
        return (List<String>) input.parameters().getOrDefault(key, List.of());
    }
}
