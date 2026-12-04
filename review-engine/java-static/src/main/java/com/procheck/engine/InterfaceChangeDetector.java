package com.procheck.engine;

import com.procheck.engine.Review.*;
import com.sun.source.tree.ClassTree;
import com.sun.source.tree.IdentifierTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.VariableTree;
import com.sun.source.util.TreeScanner;
import java.util.*;

/** Compares registered interface boundaries in the two fixed Git revisions. */
public final class InterfaceChangeDetector implements Detector {
    public static final String TRIGGER_TYPE = "mr-code-change";

    public record Watch(String file, String symbol, String observation, String responseLocation) { }

    private final String interfaceId;
    private final String contractVersion;
    private final String triggerId;
    private final String operation;
    private final List<Watch> watches;

    public InterfaceChangeDetector(String interfaceId, String contractVersion, String triggerId,
                                   String operation, List<Watch> watches) {
        this.interfaceId = interfaceId;
        this.contractVersion = contractVersion;
        this.triggerId = triggerId;
        this.operation = operation;
        this.watches = List.copyOf(watches);
    }

    @Override public String id() { return TRIGGER_TYPE + "." + interfaceId; }
    @Override public String version() { return contractVersion; }

    @Override public Result scan(Input input) {
        var output = new Review.Output();
        Map<String, List<Watch>> byPath = new LinkedHashMap<>();
        for (Watch watch : watches) {
            byPath.computeIfAbsent(watch.file, ignored -> new ArrayList<>()).add(watch);
        }
        for (Change change : input.changes()) {
            String watchedPath = byPath.containsKey(change.path()) ? change.path() : change.oldPath();
            if (!input.owns(watchedPath)) continue;
            var targets = byPath.get(watchedPath);
            if (targets != null) compare(input.git(), change, targets, output);
        }
        return output.result();
    }

    private void compare(Snapshot git, Change change, List<Watch> watches, Review.Output output) {
        JavaSource before;
        JavaSource after;
        try {
            before = read(git, git.base(), change.oldPath());
            after = read(git, git.head(), change.path());
        } catch (IllegalArgumentException ex) {
            output.mark(change.path(), "NOT_COVERED", "Java 源码解析失败，影响范围待核验");
            for (Watch watch : watches) {
                report(output, git, change, watch, null, null, "待核验");
            }
            return;
        }
        for (Watch watch : watches) {
            SymbolState oldState = inspect(before, git.base(), change.oldPath(), watch.symbol);
            SymbolState newState = inspect(after, git.head(), change.path(), watch.symbol);
            if (oldState == null && newState == null) {
                output.mark(change.path(), "NOT_COVERED", "未定位监控符号 " + watch.symbol);
                report(output, git, change, watch, null, null, "待核验");
            } else if (!Objects.equals(fingerprint(oldState), fingerprint(newState))
                    || !change.oldPath().equals(change.path())) {
                output.mark(change.path(), "HIT", "接口相关代码发生变化");
                report(output, git, change, watch, oldState, newState, "有改动");
            } else {
                output.mark(change.path(), "PASS", "监控符号的代码未变化");
            }
        }
    }

    private static JavaSource read(Snapshot git, String revision, String path) {
        return git.read(revision, path).map(JavaSource::new).orElse(null);
    }

    private record SymbolState(String fingerprint, Map<String, String> fields, Evidence evidence) { }

    private static String fingerprint(SymbolState state) {
        return state == null ? null : state.fingerprint;
    }

    private static SymbolState inspect(JavaSource source, String revision, String path, String symbol) {
        if (source == null) return null;
        String[] parts = symbol.split("#", 2);
        for (Tree definition : source.unit.getTypeDecls()) {
            if (!(definition instanceof ClassTree type) || !type.getSimpleName().contentEquals(parts[0])) continue;
            List<? extends Tree> nodes = parts.length == 1 ? List.of(type) : type.getMembers().stream()
                    .filter(member -> member instanceof MethodTree method && method.getName().contentEquals(parts[1]))
                    .toList();
            if (nodes.isEmpty()) return null;
            Map<String, String> fields = new LinkedHashMap<>();
            if (parts.length == 1) {
                for (Tree member : type.getMembers()) {
                    if (member instanceof VariableTree field && field.getType() != null) {
                        fields.put(field.getName().toString(), field.getType().toString());
                    }
                }
            }
            var annotations = type.getModifiers().getAnnotations();
            var names = new HashSet<String>();
            TreeScanner<Void, Void> identifiers = new TreeScanner<>() {
                @Override public Void visitIdentifier(IdentifierTree tree, Void unused) {
                    names.add(tree.getName().toString());
                    return null;
                }
            };
            identifiers.scan(nodes, null);
            identifiers.scan(annotations, null);
            var imports = source.unit.getImports().stream().filter(declaration -> {
                String qualified = declaration.getQualifiedIdentifier().toString();
                String imported = qualified.substring(qualified.lastIndexOf('.') + 1);
                return imported.equals("*") || names.contains(imported);
            }).map(Object::toString).sorted().toList();
            String fingerprint = source.packageName() + "\n" + imports + "\n" + annotations + "\n" + nodes;
            Tree location = nodes.get(0);
            return new SymbolState(fingerprint, fields, Review.evidence(revision, path, source.text,
                    source.start(location), source.end(location), symbol));
        }
        return null;
    }

    private void report(Review.Output output, Snapshot git, Change change, Watch watch,
                        SymbolState before, SymbolState after, String status) {
        Map<String, Object> entry = new LinkedHashMap<>();
        entry.put("interfaceId", interfaceId);
        entry.put("contractVersion", contractVersion);
        entry.put("triggerId", triggerId);
        entry.put("operation", operation);
        entry.put("path", change.path());
        entry.put("symbol", watch.symbol);
        entry.put("scope", watch.observation);
        entry.put("responseLocation", watch.responseLocation);
        entry.put("status", status);
        entry.put("voucherTypeStatus", "待核验");
        entry.put("before", before == null ? null : before.evidence);
        entry.put("after", after == null ? null : after.evidence);
        entry.put("baseSha", git.base());
        entry.put("headSha", git.head());
        entry.put("oldPath", change.oldPath());
        entry.put("oldChangedLine", changedLine(change.oldLines(), before));
        entry.put("newChangedLine", changedLine(change.lines(), after));
        if (watch.responseLocation != null) {
            entry.put("fields", fieldChanges(before == null ? Map.of() : before.fields,
                    after == null ? Map.of() : after.fields));
        }
        output.summaries.computeIfAbsent("interfaceAlerts", ignored -> new ArrayList<>()).add(entry);
    }

    private static Integer changedLine(Set<Integer> lines, SymbolState state) {
        return lines.stream().filter(line -> state == null
                || line >= state.evidence.startLine() && line <= state.evidence.endLine())
                .min(Integer::compareTo).orElse(null);
    }

    private static List<Map<String, Object>> fieldChanges(Map<String, String> before, Map<String, String> after) {
        var names = new LinkedHashSet<>(before.keySet());
        names.addAll(after.keySet());
        var changes = new ArrayList<Map<String, Object>>();
        for (String name : names) {
            String oldType = before.get(name);
            String newType = after.get(name);
            if (!Objects.equals(oldType, newType)) {
                Map<String, Object> field = new LinkedHashMap<>();
                field.put("name", name);
                field.put("before", oldType == null ? null : oldType.strip());
                field.put("after", newType == null ? null : newType.strip());
                changes.add(field);
            }
        }
        return changes;
    }
}
