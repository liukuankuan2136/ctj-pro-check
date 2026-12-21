package com.procheck.engine;

import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.JavaDetector;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.ClassTree;
import com.sun.source.tree.IdentifierTree;
import com.sun.source.tree.LiteralTree;
import com.sun.source.tree.MemberSelectTree;
import com.sun.source.tree.NewClassTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.VariableTree;

import java.util.regex.Pattern;

final class JavaDeclarationRules {
    private JavaDeclarationRules() {}

    static final class PackageCase extends JavaDetector {
        @Override public String id() { return "java.package-case"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            Tree part = source.unit.getPackageName();
            while (part instanceof MemberSelectTree selection) {
                inspect(result, source, revision, path, part, selection.getIdentifier().toString());
                part = selection.getExpression();
            }
            if (part instanceof IdentifierTree first) {
                inspect(result, source, revision, path, first, first.getName().toString());
            }
            return result;
        }

        private void inspect(Check result, JavaSource source, String revision, String path, Tree part, String segment) {
            if (segment.codePoints().noneMatch(code -> Character.toLowerCase(code) != code)) {
                return;
            }
            int line = source.end(part);
            result.hits.add(new Hit("package-case:" + segment, "包名段包含大写字母",
                    "包名段 " + segment + " 应使用小写。", "改为小写并同步包目录及引用。",
                    Review.evidence(revision, path, source.text, line, line, source.packageName())));
        }
    }

    static final class EnumNames extends JavaDetector {
        private static final Pattern CONSTANT = Pattern.compile("[A-Z][A-Z0-9]*(?:_[A-Z][A-Z0-9]*)*");
        private static final Pattern ENUM_HEADER = Pattern.compile(
                "\\s*(?:(?://[^\\n]*|/\\*(?s:.*?)\\*/)\\s*)*enum\\b"
                        + "\\s*(?:(?://[^\\n]*|/\\*(?s:.*?)\\*/)\\s*)*(\\p{javaJavaIdentifierStart}\\p{javaJavaIdentifierPart}*)");

        @Override public String id() { return "java.enum-names"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            new Symbols(source) {
                @Override public Void visitClass(ClassTree tree, Void unused) {
                    // 带有类体的枚举常量也会产生一个匿名 ENUM 节点。
                    if (tree.getKind() != Tree.Kind.ENUM || tree.getSimpleName().length() == 0) {
                        return super.visitClass(tree, unused);
                    }
                    String name = tree.getSimpleName().toString();
                    String enumSymbol = symbol() + "/" + name;
                    if (!name.endsWith("Enum")) {
                        int line = enumNameLine(source, tree);
                        result.hits.add(new Hit("enum-name:" + enumSymbol, "枚举类型缺少 Enum 后缀",
                                "枚举 " + name + " 的类型名应以 Enum 结尾。", "给枚举类型追加 Enum 后缀并同步修改引用。",
                                Review.evidence(revision, path, source.text, line, line, enumSymbol)));
                    }
                    for (Tree member : tree.getMembers()) {
                        if (!(member instanceof VariableTree variable) || !isEnumConstant(source, variable)) {
                            continue;
                        }
                        String constant = variable.getName().toString();
                        if (CONSTANT.matcher(constant).matches()) {
                            continue;
                        }
                        String constantSymbol = enumSymbol + "/" + constant;
                        int line = source.start(variable.getType());
                        result.hits.add(new Hit("enum-constant:" + constantSymbol, "枚举成员名称未按大写下划线分词",
                                "枚举成员 " + constant + " 应使用大写单词，单词间以下划线分隔。",
                                "重命名成员并同步核对引用与外部序列化契约。",
                                Review.evidence(revision, path, source.text, line, line, constantSymbol)));
                    }
                    return super.visitClass(tree, unused);
                }
            }.scan(source.unit, null);
            return result;
        }

        private static boolean isEnumConstant(JavaSource source, VariableTree member) {
            // javac 为枚举常量合成类型节点，其起点在成员名处，源码中没有类型节点的终点。
            return member.getInitializer() instanceof NewClassTree && member.getType() != null
                    && source.positions.getStartPosition(source.unit, member.getType()) >= 0
                    && source.positions.getEndPosition(source.unit, member.getType()) < 0;
        }

        private static int enumNameLine(JavaSource source, ClassTree tree) {
            long declaration = source.positions.getStartPosition(source.unit, tree);
            long modifiersEnd = source.positions.getEndPosition(source.unit, tree.getModifiers());
            int start = (int) Math.max(declaration, modifiersEnd);
            var header = ENUM_HEADER.matcher(source.text).region(start, source.text.length());
            return header.lookingAt() ? source.line(header.start(1)) : source.start(tree);
        }
    }

    static final class LongSuffix extends JavaDetector {
        private static final Pattern ESCAPED_LOWER_L = Pattern.compile("\\\\u+006[cC]$");

        @Override public String id() { return "java.long-literal-suffix"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            new Symbols(source) {
                @Override public Void visitVariable(VariableTree tree, Void unused) {
                    names.addLast(tree.getName().toString());
                    try { return super.visitVariable(tree, unused); }
                    finally { names.removeLast(); }
                }

                @Override public Void visitLiteral(LiteralTree tree, Void unused) {
                    if (tree.getKind() != Tree.Kind.LONG_LITERAL) {
                        return super.visitLiteral(tree, unused);
                    }
                    int start = (int) source.positions.getStartPosition(source.unit, tree);
                    int end = (int) source.positions.getEndPosition(source.unit, tree);
                    String literal = source.text.substring(start, end);
                    if (literal.endsWith("l") || ESCAPED_LOWER_L.matcher(literal).find()) {
                        result.hits.add(new Hit("long-suffix:" + symbol() + ":" + tree.getValue(),
                                "长整数字面量使用小写 l 后缀", "长整数字面量的后缀应使用大写 L。",
                                "把小写 l 换成大写 L，保留原进制和数值。",
                                Review.evidence(revision, path, source.text, source.start(tree), source.end(tree), symbol())));
                    }
                    return super.visitLiteral(tree, unused);
                }
            }.scan(source.unit, null);
            return result;
        }
    }
}
