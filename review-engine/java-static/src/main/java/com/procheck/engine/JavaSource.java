package com.procheck.engine;

import com.sun.source.tree.*;
import com.sun.source.util.*;
import java.net.URI;
import java.util.*;
import javax.tools.*;

final class JavaSource {
    final String text;
    final CompilationUnitTree unit;
    final SourcePositions positions;

    JavaSource(String source) {
        text = Review.normalize(source);
        JavaCompiler compiler = ToolProvider.getSystemJavaCompiler();
        if (compiler == null) throw new IllegalStateException("Java 解析需要 JDK");
        var diagnostics = new DiagnosticCollector<JavaFileObject>();
        var file = new SimpleJavaFileObject(URI.create("string:///Source.java"), JavaFileObject.Kind.SOURCE) {
            @Override public CharSequence getCharContent(boolean ignoreEncodingErrors) { return text; }
        };
        try (var manager = compiler.getStandardFileManager(diagnostics, Locale.ROOT, null)) {
            JavacTask task = (JavacTask) compiler.getTask(null, manager, diagnostics,
                    List.of("-proc:none"), null, List.of(file));
            unit = task.parse().iterator().next();
            positions = Trees.instance(task).getSourcePositions();
            for (var diagnostic : diagnostics.getDiagnostics()) {
                if (diagnostic.getKind() == Diagnostic.Kind.ERROR) {
                    throw new IllegalArgumentException("Java 第 " + diagnostic.getLineNumber() + " 行：" + diagnostic.getMessage(Locale.ROOT));
                }
            }
        } catch (java.io.IOException e) {
            throw new IllegalArgumentException("无法解析 Java", e);
        }
    }

    int line(long offset) { return (int) unit.getLineMap().getLineNumber(Math.max(0, offset)); }
    int start(Tree tree) { return line(positions.getStartPosition(unit, tree)); }
    int end(Tree tree) { return line(Math.max(0, positions.getEndPosition(unit, tree) - 1)); }
    String packageName() { return unit.getPackageName() == null ? "" : unit.getPackageName().toString(); }
}
