package com.procheck.engine;

import com.sun.source.tree.*;
import com.sun.source.util.*;
import com.procheck.engine.Review.Input;
import javax.lang.model.element.Element;
import javax.lang.model.util.Elements;
import javax.lang.model.util.Types;
import java.util.*;
import javax.tools.*;

final class JavaSource {
    final String text;
    final CompilationUnitTree unit;
    final SourcePositions positions;
    final DocTrees docTrees;
    private final Trees trees;
    final Elements elements;
    final Types types;

    JavaSource(String source) {
        this(source, "Source.java", null, null);
    }

    JavaSource(String source, String path, Input input, String revision) {
        text = Review.normalize(source);
        JavaCompiler compiler = ToolProvider.getSystemJavaCompiler();
        if (compiler == null) {
            throw new IllegalStateException("Java 解析需要 JDK");
        }
        var diagnostics = new DiagnosticCollector<JavaFileObject>();
        var file = new SnapshotJavaFiles.File(path, text, null);
        try (var manager = compiler.getStandardFileManager(diagnostics, Locale.ROOT, null)) {
            manager.setLocationFromPaths(StandardLocation.CLASS_PATH, List.of());
            var snapshotFiles = input == null ? null : new SnapshotJavaFiles(manager, input, revision, path);
            JavacTask task = (JavacTask) compiler.getTask(null, snapshotFiles == null ? manager : snapshotFiles,
                    diagnostics, List.of("-proc:none", "-implicit:none"), null, List.of(file));
            unit = task.parse().iterator().next();
            for (var diagnostic : diagnostics.getDiagnostics()) {
                if (diagnostic.getKind() == Diagnostic.Kind.ERROR) {
                    throw new IllegalArgumentException("Java 第 " + diagnostic.getLineNumber() + " 行：" + diagnostic.getMessage(Locale.ROOT));
                }
            }
            trees = Trees.instance(task);
            docTrees = DocTrees.instance(task);
            elements = task.getElements();
            types = task.getTypes();
            positions = trees.getSourcePositions();
            if (snapshotFiles != null) {
                snapshotFiles.setPrimaryPackage(packageName());
                // Only attribute symbols. Some symbols remain usable when a different dependency is missing.
                task.analyze();
            }
        } catch (java.io.IOException e) {
            throw new IllegalArgumentException("无法解析 Java", e);
        }
    }

    Element element(TreePath path) { return trees.getElement(path); }
    TreePath declaration(Element element) { return trees.getPath(element); }
    javax.lang.model.type.TypeMirror type(TreePath path) { return trees.getTypeMirror(path); }

    int line(long offset) { return (int) unit.getLineMap().getLineNumber(Math.max(0, offset)); }
    int start(Tree tree) { return line(positions.getStartPosition(unit, tree)); }
    int end(Tree tree) { return line(Math.max(0, positions.getEndPosition(unit, tree) - 1)); }
    String packageName() { return unit.getPackageName() == null ? "" : unit.getPackageName().toString(); }
}
