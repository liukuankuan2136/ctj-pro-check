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

    public record Watch(String file, String symbol, String observation, String responseLocation,
                        String responseLocationLabel, Map<String, String> attributes) {
        public Watch {
            attributes = attributes == null ? Map.of() : Map.copyOf(attributes);
        }

        public Watch(String file, String symbol, String observation, String responseLocation) {
            this(file, symbol, observation, responseLocation, null, Map.of());
        }
    }

    private final String interfaceId;
    private final String contractVersion;
    private final String triggerId;
    private final String operation;
    private final String interfaceTitle;
    private final String productId;
    private final String productName;
    private final List<Watch> watches;
    private final Map<String, String> contractFields;

    public InterfaceChangeDetector(String interfaceId, String contractVersion, String triggerId,
                                   String operation, List<Watch> watches) {
        this(interfaceId, contractVersion, triggerId, operation, null, null, null, watches, Map.of());
    }

    public InterfaceChangeDetector(String interfaceId, String contractVersion, String triggerId,
                                   String operation, String interfaceTitle, String productId,
                                   String productName, List<Watch> watches) {
        this(interfaceId, contractVersion, triggerId, operation, interfaceTitle, productId,
                productName, watches, Map.of());
    }

    public InterfaceChangeDetector(String interfaceId, String contractVersion, String triggerId,
                                   String operation, String interfaceTitle, String productId,
                                   String productName, List<Watch> watches,
                                   Map<String, String> contractFields) {
        this.interfaceId = interfaceId;
        this.contractVersion = contractVersion;
        this.triggerId = triggerId;
        this.operation = operation;
        this.interfaceTitle = interfaceTitle;
        this.productId = productId;
        this.productName = productName;
        this.watches = List.copyOf(watches);
        this.contractFields = contractFields == null ? Map.of() : Map.copyOf(contractFields);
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

    private record SymbolState(String fingerprint, Map<String, String> fields, String text, Evidence evidence) { }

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
                    // 静态常量不是响应字段；换到其他响应模型时它们的变化不应被当成接口变化。
                    if (member instanceof VariableTree field && field.getType() != null
                            && !field.getModifiers().getFlags().contains(javax.lang.model.element.Modifier.STATIC)) {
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
            var evidence = Review.evidence(revision, path, source.text,
                    source.start(location), source.end(location), symbol);
            // 方法级监控保留源码原文（按文件行号截取），而不是 AST 的 toString：
            // 后者会重排空白，行号会和 Git diff 对不上。
            String text = parts.length == 2
                    ? methodText(source.text, evidence.startLine(), evidence.endLine()) : null;
            return new SymbolState(fingerprint, fields, text, evidence);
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
        entry.put("interfaceTitle", interfaceTitle);
        entry.put("productId", productId);
        entry.put("productName", productName);
        entry.put("path", change.path());
        entry.put("symbol", watch.symbol);
        entry.put("scope", watch.observation);
        entry.put("responseLocation", watch.responseLocation);
        if (watch.responseLocationLabel != null && !watch.responseLocationLabel.isBlank()) {
            entry.put("responseLocationLabel", watch.responseLocationLabel);
        }
        entry.put("status", status);
        if (!watch.attributes.isEmpty()) entry.put("attributes", watch.attributes);
        entry.put("before", before == null ? null : before.evidence);
        entry.put("after", after == null ? null : after.evidence);
        entry.put("baseSha", git.base());
        entry.put("headSha", git.head());
        entry.put("oldPath", change.oldPath());
        entry.put("oldChangedLine", changedLine(change.oldLines(), before));
        entry.put("newChangedLine", changedLine(change.lines(), after));
        entry.put("oldChangedLines", capped(change.oldLines()));
        entry.put("newChangedLines", capped(change.lines()));
        if (!contractFields.isEmpty()) entry.put("contractFields", contractFields);
        if (watch.symbol.contains("#")) {
            if (before != null && before.text != null) entry.put("beforeText", before.text);
            if (after != null && after.text != null) entry.put("afterText", after.text);
        }
        if (watch.responseLocation != null) {
            entry.put("fields", fieldChanges(before == null ? Map.of() : before.fields,
                    after == null ? Map.of() : after.fields));
        }
        entry.put("impact", impactSummary(watch, before, after, status));
        entry.put("impactPoints", impactPoints(watch, before, after, status));
        output.summaries.computeIfAbsent("interfaceAlerts", ignored -> new ArrayList<>()).add(entry);
    }

    /**
     * 影响说明只根据变更前后的字段签名和契约里的响应位置推导。
     * 它不读取调用方信息，所以措辞停在“可能受影响”，不声称已确认的下游。
     */
    private static String impactSummary(Watch watch, SymbolState before, SymbolState after, String status) {
        if ("待核验".equals(status)) return "未能完整定位或解析这段代码，影响需要人工核验。";
        if (watch.responseLocation == null || watch.responseLocation.isBlank()) {
            return "改动落在「" + watch.observation + "」相关代码；这里不是响应模型，未提取字段级差异。";
        }
        int changed = changedFieldNames(before, after).size();
        return "对应" + locationLabel(watch)
                + (changed == 0 ? "，未发现字段签名变化。" : "，本次字段签名变化 " + changed + " 处。");
    }

    private static List<String> impactPoints(Watch watch, SymbolState before, SymbolState after, String status) {
        if ("待核验".equals(status)) {
            return List.of("代码未能完整解析，无法确定具体改了哪些字段或行为，需要人工核验。");
        }
        if (watch.responseLocation == null || watch.responseLocation.isBlank()) {
            return List.of("该监控点不是响应模型，无法把改动归到具体字段；需结合代码位置和提交内容判断影响。");
        }
        Map<String, String> oldFields = before == null ? Map.of() : before.fields;
        Map<String, String> newFields = after == null ? Map.of() : after.fields;
        var points = new ArrayList<String>();
        for (String name : changedFieldNames(before, after)) {
            String oldType = oldFields.get(name);
            String newType = newFields.get(name);
            if (oldType != null && newType == null) {
                points.add("字段 " + name + " 被删除：仍在读取该字段的调用方会拿不到数据。");
            } else if (oldType == null) {
                points.add("新增字段 " + name + "，类型为" + typeLabel(newType)
                        + "：旧调用方一般会忽略；如果对响应做严格结构校验，需要同步放行。");
            } else {
                points.add("字段 " + name + " 由" + typeLabel(oldType) + "改为" + typeLabel(newType)
                        + "：按旧类型读取的调用方可能解析失败或得到不同的值。");
            }
        }
        if (points.isEmpty()) points.add("没有可提取的字段签名变化；如果代码确有改动，影响需要人工确认。");
        return List.copyOf(points);
    }

    private static Set<String> changedFieldNames(SymbolState before, SymbolState after) {
        Map<String, String> oldFields = before == null ? Map.of() : before.fields;
        Map<String, String> newFields = after == null ? Map.of() : after.fields;
        var names = new LinkedHashSet<String>(oldFields.keySet());
        names.addAll(newFields.keySet());
        names.removeIf(name -> Objects.equals(oldFields.get(name), newFields.get(name)));
        return names;
    }

    /** 位置说明由契约提供，避免在引擎里写死某个产品的响应结构。 */
    private static String locationLabel(Watch watch) {
        if (watch.responseLocationLabel != null && !watch.responseLocationLabel.isBlank()) {
            return watch.responseLocationLabel.strip();
        }
        return "响应位置 " + watch.responseLocation;
    }

    private static String typeLabel(String type) {
        if (type == null || type.isBlank()) return "无";
        return switch (type.strip()) {
            case "String", "java.lang.String" -> "文本（String）";
            case "Integer", "int", "java.lang.Integer" -> "整数（Integer）";
            case "Long", "long", "java.lang.Long" -> "长整数（Long）";
            case "Boolean", "boolean", "java.lang.Boolean" -> "布尔（Boolean）";
            case "BigDecimal", "java.math.BigDecimal" -> "金额/小数（BigDecimal）";
            case "Date", "java.util.Date" -> "日期（Date）";
            case "LocalDate" -> "日期（LocalDate）";
            case "LocalDateTime" -> "日期时间（LocalDateTime）";
            default -> type.strip();
        };
    }

    private static String methodText(String source, int startLine, int endLine) {
        String[] lines = Review.normalize(source).split("\n", -1);
        int start = Math.max(1, Math.min(startLine, lines.length));
        int end = Math.max(start, Math.min(endLine, lines.length));
        String text = String.join("\n", Arrays.copyOfRange(lines, start - 1, end));
        return text.length() <= 12000 ? text : text.substring(0, 12000) + "\n...（已截断）";
    }

    private static Integer changedLine(Set<Integer> lines, SymbolState state) {
        return lines.stream().filter(line -> state == null
                || line >= state.evidence.startLine() && line <= state.evidence.endLine())
                .min(Integer::compareTo).orElse(null);
    }

    private static List<Integer> capped(Set<Integer> lines) {
        return lines.stream().sorted().limit(200).toList();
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
