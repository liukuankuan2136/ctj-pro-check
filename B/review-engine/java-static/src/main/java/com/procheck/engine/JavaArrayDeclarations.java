package com.procheck.engine;

import com.procheck.engine.JavaLayoutRules.LexicalDetector;
import com.procheck.engine.JavaRules.Check;
import com.procheck.engine.JavaRules.Symbols;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.sun.source.tree.AnnotatedTypeTree;
import com.sun.source.tree.ArrayTypeTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.VariableTree;

/** 按变量声明的原始 token 核对 Java 数组维度的位置和空白。 */
final class JavaArrayDeclarations extends LexicalDetector {
    @Override public String id() { return "java.array-bracket-placement"; }
    @Override String coverageGap() { return "数组声明或类型注解处的原始维度位置无法核对"; }

    @Override void inspect(Input input, JavaSource source, String revision, String path,
                           JavaLexical lexical, Check result) {
        new Symbols(source) {
            @Override public Void visitVariable(VariableTree declaration, Void unused) {
                if (withoutAnnotations(declaration.getType()) instanceof ArrayTypeTree array) {
                    inspectArray(declaration, array);
                }
                return super.visitVariable(declaration, unused);
            }

            private void inspectArray(VariableTree declaration, ArrayTypeTree array) {
                long declarationEnd = source.positions.getEndPosition(source.unit, declaration);
                if (declarationEnd < 0) {
                    return;
                }
                long limit = declaration.getInitializer() == null ? declarationEnd
                        : source.positions.getStartPosition(source.unit, declaration.getInitializer());
                Tree element = withoutAnnotations(array.getType());
                int dimensions = 1;
                while (element instanceof ArrayTypeTree nested) {
                    element = withoutAnnotations(nested.getType());
                    dimensions++;
                }
                long elementEnd = source.positions.getEndPosition(source.unit, element);
                String name = declaration.getName().toString();
                var nameToken = JavaIdentifierRules.DeclarationNames.findName(lexical, name, elementEnd, limit, false);
                if (elementEnd < 0 || nameToken == null) {
                    result.unknown = true;
                    return;
                }

                var cursor = lexical.firstCodeAtOrAfter(elementEnd);
                long previousEnd = elementEnd;
                int prefixDimensions = 0;
                JavaLexical.Token violation = null;
                while (cursor != null && cursor.start() < nameToken.start()) {
                    String token = lexical.raw(cursor);
                    if (token.equals(".")) {
                        // 可变参数的省略号对应 AST 的一层数组，不按数组方括号检查。
                        return;
                    }
                    if (!token.equals("[")) {
                        result.unknown = true;
                        return;
                    }
                    var close = lexical.firstCodeAtOrAfter(cursor.end());
                    if (close == null || !lexical.raw(close).equals("]")) {
                        result.unknown = true;
                        return;
                    }
                    if (violation == null && (cursor.start() != previousEnd || close.start() != cursor.end())) {
                        violation = cursor;
                    }
                    prefixDimensions++;
                    previousEnd = close.end();
                    cursor = lexical.firstCodeAtOrAfter(previousEnd);
                }
                if (prefixDimensions < dimensions) {
                    var next = lexical.firstCodeAtOrAfter(nameToken.end());
                    if (next == null || next.start() >= limit || !lexical.raw(next).equals("[")) {
                        result.unknown = true;
                        return;
                    }
                    violation = next;
                }
                if (violation != null) {
                    int line = source.line(violation.start());
                    result.hits.add(new Hit("array-brackets:" + symbol() + ":" + name,
                            "数组变量的方括号位置不符合规约",
                            "变量 " + name + " 的数组维度应位于声明名之前，紧接元素类型。",
                            "把数组维度写在类型一侧，例如 String[] names。",
                            Review.evidence(revision, path, source.text, line, line, symbol())));
                }
            }
        }.scan(source.unit, null);
    }

    private static Tree withoutAnnotations(Tree tree) {
        while (tree instanceof AnnotatedTypeTree annotated) {
            tree = annotated.getUnderlyingType();
        }
        return tree;
    }
}
