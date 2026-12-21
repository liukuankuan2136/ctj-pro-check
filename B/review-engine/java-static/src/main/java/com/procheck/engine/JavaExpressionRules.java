package com.procheck.engine;

import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.JavaDetector;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.AssignmentTree;
import com.sun.source.tree.CompoundAssignmentTree;
import com.sun.source.tree.MethodInvocationTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.tree.NewClassTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.TypeCastTree;

import java.util.List;
import java.util.regex.Pattern;

final class JavaExpressionRules {
    private static final Pattern UNICODE_ESCAPE = Pattern.compile("\\\\u+[0-9a-fA-F]{4}");

    private JavaExpressionRules() {}

    abstract static class Punctuation extends JavaDetector {
        @Override String coverageGap() { return "无法从原始 Java 源码确定相邻标点和空白的位置"; }
    }

    static final class CastSpacing extends Punctuation {
        @Override public String id() { return "java.cast-spacing"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            new Symbols(source) {
                @Override public Void visitTypeCast(TypeCastTree cast, Void unused) {
                    var gap = gap(source, cast.getType(), cast.getExpression(), ')', result);
                    if (gap != null && !gap.trailing().isEmpty()) {
                        result.hits.add(new Hit("cast-spacing:" + symbol() + ":" + cast,
                                "强转右括号与值未紧接", "强转右括号与操作数应直接相邻。",
                                "移除间隔；有必要保留的注释放到强转表达式之前。",
                                Review.evidence(revision, path, source.text, gap.line(), gap.line(), symbol())));
                    }
                    return super.visitTypeCast(cast, unused);
                }
            }.scan(source.unit, null);
            return result;
        }
    }

    static final class ParameterSpacing extends Punctuation {
        @Override public String id() { return "java.parameter-spacing"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            new Symbols(source) {
                @Override public Void visitMethod(MethodTree method, Void unused) {
                    var receiver = method.getReceiverParameter();
                    if (receiver != null && !method.getParameters().isEmpty()) {
                        inspect(List.of(receiver, method.getParameters().get(0)), "receiver:" + method.getName());
                    }
                    inspect(method.getParameters(), "declaration:" + method.getName());
                    return super.visitMethod(method, unused);
                }

                @Override public Void visitMethodInvocation(MethodInvocationTree call, Void unused) {
                    inspect(call.getArguments(), "call:" + call.getMethodSelect());
                    return super.visitMethodInvocation(call, unused);
                }

                @Override public Void visitNewClass(NewClassTree constructor, Void unused) {
                    inspect(constructor.getArguments(), "constructor:" + constructor.getIdentifier());
                    return super.visitNewClass(constructor, unused);
                }

                private void inspect(List<? extends Tree> parameters, String owner) {
                    for (int index = 1; index < parameters.size(); index++) {
                        Tree before = parameters.get(index - 1);
                        Tree after = parameters.get(index);
                        var gap = gap(source, before, after, ',', result);
                        if (gap != null && !gap.trailing().contains("\n") && !hasOneSpace(gap.trailing())) {
                            String key = "parameter-spacing:" + symbol() + ":" + owner + ":" + before + "," + after;
                            result.hits.add(new Hit(key, "参数逗号后间距不规范", "同一行的相邻参数之间，逗号后应有一个空格。",
                                    "在逗号后保留一个空格，或在逗号后换行。",
                                    Review.evidence(revision, path, source.text, gap.line(), gap.line(), symbol())));
                        }
                    }
                }
            }.scan(source.unit, null);
            return result;
        }

        private static boolean hasOneSpace(String text) {
            return text.equals(" ") || text.startsWith(" /*");
        }
    }

    static final class NestedAssignment extends JavaDetector {
        @Override public String id() { return "java.nested-assignment"; }

        @Override Check check(Input input, JavaSource source, String revision, String path) {
            var result = new Check();
            new Symbols(source) {
                @Override public Void visitAssignment(AssignmentTree assignment, Void unused) {
                    inspect(assignment);
                    return super.visitAssignment(assignment, unused);
                }

                @Override public Void visitCompoundAssignment(CompoundAssignmentTree assignment, Void unused) {
                    inspect(assignment);
                    return super.visitCompoundAssignment(assignment, unused);
                }

                private void inspect(Tree assignment) {
                    // 注解键值对在 javac 中也表示为 AssignmentTree。
                    Tree.Kind parent = getCurrentPath().getParentPath().getLeaf().getKind();
                    if (parent == Tree.Kind.EXPRESSION_STATEMENT || parent == Tree.Kind.ANNOTATION) {
                        return;
                    }
                    result.hits.add(new Hit("nested-assignment:" + symbol() + ":" + assignment,
                            "在其他表达式内赋值", "赋值结果嵌入了其他表达式。",
                            "在保留原求值顺序和短路条件的前提下，将赋值提取为独立语句。",
                            Review.evidence(revision, path, source.text, source.start(assignment),
                                    source.end(assignment), symbol())));
                }
            }.scan(source.unit, null);
            return result;
        }
    }

    private record Gap(int line, String trailing) {}

    // AST 已给出相邻语法节点的边界，只在节点之间识别标点和注释。
    private static Gap gap(JavaSource source, Tree before, Tree after, char separator, Check result) {
        long start = source.positions.getEndPosition(source.unit, before);
        long end = source.positions.getStartPosition(source.unit, after);
        if (start >= 0 && end >= start && end <= source.text.length()) {
            String raw = source.text.substring((int) start, (int) end);
            int position = skipTrivia(raw, 0);
            if (!UNICODE_ESCAPE.matcher(raw).find() && position < raw.length()
                    && raw.charAt(position) == separator && skipTrivia(raw, position + 1) == raw.length()) {
                return new Gap(source.line(start + position), raw.substring(position + 1));
            }
        }
        result.unknown = true;
        return null;
    }

    private static int skipTrivia(String raw, int position) {
        while (position < raw.length()) {
            if (" \t\f\n".indexOf(raw.charAt(position)) >= 0) {
                position++;
            } else if (raw.startsWith("/*", position)) {
                int end = raw.indexOf("*/", position + 2);
                if (end < 0) {
                    return position;
                }
                position = end + 2;
            } else if (raw.startsWith("//", position)) {
                int end = raw.indexOf('\n', position + 2);
                if (end < 0) {
                    return position;
                }
                position = end + 1;
            } else {
                break;
            }
        }
        return position;
    }
}
