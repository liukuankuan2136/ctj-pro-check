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

    /**
     * 契约声明的关联符号。AI 只拿到单个方法时看不到配套改动，会把跨文件的配套修改
     * 误判成写错方法名；这里由契约显式声明“解释这个变更需要一起看哪些代码”。
     */
    public record Related(String file, String symbol, String relation) { }

    private static final int MAX_RELATED_TEXT = 4000;

    private final String interfaceId;
    private final String contractVersion;
    private final String triggerId;
    private final String operation;
    private final String interfaceTitle;
    private final String productId;
    private final String productName;
    private final List<Watch> watches;
    private final Map<String, String> contractFields;
    private final List<Related> related;

    public InterfaceChangeDetector(String interfaceId, String contractVersion, String triggerId,
                                   String operation, List<Watch> watches) {
        this(interfaceId, contractVersion, triggerId, operation, null, null, null, watches, Map.of(), List.of());
    }

    public InterfaceChangeDetector(String interfaceId, String contractVersion, String triggerId,
                                   String operation, String interfaceTitle, String productId,
                                   String productName, List<Watch> watches) {
        this(interfaceId, contractVersion, triggerId, operation, interfaceTitle, productId,
                productName, watches, Map.of(), List.of());
    }

    public InterfaceChangeDetector(String interfaceId, String contractVersion, String triggerId,
                                   String operation, String interfaceTitle, String productId,
                                   String productName, List<Watch> watches,
                                   Map<String, String> contractFields) {
        this(interfaceId, contractVersion, triggerId, operation, interfaceTitle, productId,
                productName, watches, contractFields, List.of());
    }

    public InterfaceChangeDetector(String interfaceId, String contractVersion, String triggerId,
                                   String operation, String interfaceTitle, String productId,
                                   String productName, List<Watch> watches,
                                   Map<String, String> contractFields, List<Related> related) {
        this.interfaceId = interfaceId;
        this.contractVersion = contractVersion;
        this.triggerId = triggerId;
        this.operation = operation;
        this.interfaceTitle = interfaceTitle;
        this.productId = productId;
        this.productName = productName;
        this.watches = List.copyOf(watches);
        this.contractFields = contractFields == null ? Map.of() : Map.copyOf(contractFields);
        this.related = related == null ? List.of() : List.copyOf(related);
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

    /** 类级监控下单个方法的源码切片，用于发现“字段没变但方法体变了”的工具类改动。 */
    private record MethodSlice(String text, int startLine, int endLine) { }

    /**
     * annotations：字段名 → 规范化注解串，用来发现 @JsonProperty、@Range 这类序列化名或校验条件变化。
     * methods：类级监控下 方法签名 → 源码切片；请求 DTO 和工具类通常没有字段变化，只有方法或注解变化。
     * lines：整份文件的规范化行，供报告阶段按行号重建变更方法文本。
     */
    private record SymbolState(String fingerprint, Map<String, String> fields,
                               Map<String, String> annotations, Map<String, MethodSlice> methods,
                               String[] lines, String text, Evidence evidence) { }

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
            Map<String, String> fieldAnnotations = new LinkedHashMap<>();
            Map<String, MethodSlice> methods = new LinkedHashMap<>();
            if (parts.length == 1) {
                for (Tree member : type.getMembers()) {
                    // 静态常量不是响应字段；换到其他响应模型时它们的变化不应被当成接口变化。
                    if (member instanceof VariableTree field && field.getType() != null
                            && !field.getModifiers().getFlags().contains(javax.lang.model.element.Modifier.STATIC)) {
                        fields.put(field.getName().toString(), field.getType().toString());
                        // 序列化名和校验条件不在类型里，只比字段签名会漏掉 @JsonProperty、@Range 这类破坏性变化。
                        String annotations = field.getModifiers().getAnnotations().toString();
                        if (!annotations.isBlank()) fieldAnnotations.put(field.getName().toString(), annotations);
                    }
                    // 请求 DTO 的校验条件、工具类的转换逻辑都在方法或构造器里，字段对比看不到。
                    if (member instanceof MethodTree method) {
                        int start = source.start(method);
                        int end = source.end(method);
                        methods.put(method.getName() + "/" + method.getParameters().size(),
                                new MethodSlice(methodText(source.text, start, end), start, end));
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
            // 类级监控也要给模型可读的文本，否则响应模型的变化只能停在字段列表上，
            // 注解和序列化名的解释就只能靠猜。这里只取类声明和字段声明，不送整个类体。
            String text = parts.length == 2
                    ? methodText(source.text, evidence.startLine(), evidence.endLine())
                    : classText(source.text, evidence.startLine(), evidence.endLine());
            return new SymbolState(fingerprint, fields, fieldAnnotations, methods,
                    Review.normalize(source.text).split("\n", -1), text, evidence);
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
        } else {
            // 类级监控没有方法体；字段没变但方法变了时（DTO 校验、工具类转换），
            // 只给类声明会让模型无从解释，这里补上发生变化的那个方法。
            var changed = changedMethods(before, after);
            entry.put("methodChanges", changed);
            var slices = methodText(before, after, changed);
            if (slices != null) {
                entry.put("beforeText", slices.get("before"));
                entry.put("afterText", slices.get("after"));
            } else {
                // 方法没变但字段或注解变了：类声明文本已经带了文件行号，直接作为前后文本。
                if (before != null && before.text != null) entry.put("beforeText", before.text);
                if (after != null && after.text != null) entry.put("afterText", after.text);
            }
        }
        // 请求 DTO 没有 responseLocation，但它的字段类型和校验注解同样是契约变化，
        // 所以字段和注解差异与响应位置无关，始终计算。
        entry.put("fields", fieldChanges(before == null ? Map.of() : before.fields,
                after == null ? Map.of() : after.fields));
        entry.put("fieldAnnotations", annotationChanges(
                before == null ? Map.of() : before.annotations,
                after == null ? Map.of() : after.annotations));
        if (!related.isEmpty()) entry.put("relatedContext", relatedContext(git, change));
        entry.put("impact", impactSummary(watch, before, after, status));
        entry.put("impactPoints", impactPoints(watch, before, after, status));
        output.summaries.computeIfAbsent("interfaceAlerts", ignored -> new ArrayList<>()).add(entry);
    }

    /**
     * 类级监控里发生变化的成员方法。只返回方法名，用来给模型定位；
     * 具体文本由 methodText 从两侧原文按行号切片，保证行号和 Git diff 对得上。
     */
    private static List<String> changedMethods(SymbolState before, SymbolState after) {
        Map<String, MethodSlice> oldMethods = before == null ? Map.of() : before.methods;
        Map<String, MethodSlice> newMethods = after == null ? Map.of() : after.methods;
        var names = new LinkedHashSet<String>(oldMethods.keySet());
        names.addAll(newMethods.keySet());
        names.removeIf(name -> {
            MethodSlice oldSlice = oldMethods.get(name);
            MethodSlice newSlice = newMethods.get(name);
            return oldSlice != null && newSlice != null && Objects.equals(oldSlice.text(), newSlice.text());
        });
        return List.copyOf(names);
    }

    /** 类级监控只送变化方法的前后文本；同时变化多个方法时按上限截断，避免提示词过大。 */
    private static Map<String, String> methodText(SymbolState before, SymbolState after, List<String> methods) {
        if (methods.isEmpty()) return null;
        String beforeText = join(before, methods);
        String afterText = join(after, methods);
        if (beforeText == null || afterText == null) return null;
        return Map.of("before", beforeText, "after", afterText);
    }

    /**
     * 方法切片带着原始文件行号输出。模型引用的是文件行号，如果只给相对的片段文本，
     * 校验阶段按起始行推算就会整体偏移，出现“引用行不在变更行内”的误判。
     */
    private static String join(SymbolState state, List<String> methods) {
        if (state == null) return null;
        var parts = new ArrayList<String>();
        for (String name : methods) {
            MethodSlice slice = state.methods.get(name);
            if (slice == null) return null;
            var numbered = new StringBuilder();
            for (int line = slice.startLine(); line <= slice.endLine(); line++) {
                if (line - 1 >= state.lines.length) break;
                numbered.append(line).append(": ").append(state.lines[line - 1]).append('\n');
            }
            parts.add(numbered.toString());
        }
        String text = String.join("\n", parts);
        return text.length() <= 8000 ? text : text.substring(0, 8000) + "\n...（已截断）";
    }

    /**
     * 只读基线版本的相关代码，作为“解释这次变更需要一起看什么”的上下文。
     * 没找到的符号不报错也不猜：调用方会看到上下文不全，并据此降低置信度。
     */
    private List<Map<String, Object>> relatedContext(Snapshot git, Change change) {
        var result = new ArrayList<Map<String, Object>>();
        for (Related item : related) {
            String path = item.file().equals(change.path()) || item.file().equals(change.oldPath())
                    ? (item.file().equals(change.path()) ? change.path() : change.oldPath())
                    : item.file();
            String text;
            try {
                text = git.read(git.head(), path)
                        .or(() -> git.read(git.base(), path))
                        .orElse(null);
            } catch (IllegalArgumentException ex) {
                text = null;
            }
            Map<String, Object> context = new LinkedHashMap<>();
            context.put("file", path);
            context.put("symbol", item.symbol());
            context.put("relation", item.relation());
            if (text == null) {
                context.put("status", "MISSING");
            } else {
                String snippet = snippet(text, item.symbol());
                context.put("status", snippet == null ? "MISSING" : "OK");
                if (snippet != null) context.put("text", snippet);
            }
            result.add(context);
        }
        return List.copyOf(result);
    }

    /**
     * 类级取类体前若干行，方法级取方法体；上下文是辅助材料，因此只截取有限片段。
     * 方法名按“标识符边界”匹配，避免 convert 命中 convertDataType 之类的同前缀方法。
     */
    private static String snippet(String source, String symbol) {
        String[] parts = symbol.split("#", 2);
        String[] lines = Review.normalize(source).split("\n", -1);
        java.util.regex.Pattern method = parts.length == 2
                ? java.util.regex.Pattern.compile("(^|[^\\w$])" + java.util.regex.Pattern.quote(parts[1]) + "\\s*\\(")
                : null;
        int marker = -1;
        for (int i = 0; i < lines.length; i++) {
            String line = lines[i];
            if (parts.length == 1) {
                if (line.matches(".*\\b(class|interface|record|enum)\\s+" + java.util.regex.Pattern.quote(parts[0]) + "\\b.*")) {
                    marker = i;
                    break;
                }
            } else if (!line.stripLeading().startsWith("*") && !line.stripLeading().startsWith("//")
                    && method.matcher(line).find()) {
                marker = i;
                break;
            }
        }
        if (marker < 0) return null;
        int end = Math.min(lines.length, marker + (parts.length == 2 ? 60 : 200));
        String text = String.join("\n", Arrays.copyOfRange(lines, marker, end));
        return text.length() <= MAX_RELATED_TEXT ? text : text.substring(0, MAX_RELATED_TEXT) + "\n...（已截断）";
    }

    private static List<Map<String, Object>> annotationChanges(Map<String, String> before, Map<String, String> after) {
        var names = new LinkedHashSet<>(before.keySet());
        names.addAll(after.keySet());
        var changes = new ArrayList<Map<String, Object>>();
        for (String name : names) {
            String oldValue = before.get(name);
            String newValue = after.get(name);
            if (Objects.equals(oldValue, newValue)) continue;
            Map<String, Object> change = new LinkedHashMap<>();
            change.put("name", name);
            change.put("before", oldValue);
            change.put("after", newValue);
            changes.add(change);
        }
        return changes;
    }

    /**
     * 影响说明只根据变更前后的字段签名和契约里的响应位置推导。
     * 它不读取调用方信息，所以措辞停在“可能受影响”，不声称已确认的下游。
     */
    private static String impactSummary(Watch watch, SymbolState before, SymbolState after, String status) {
        if ("待核验".equals(status)) return "未能完整定位或解析这段代码，影响需要人工核验。";
        int changed = changedFieldNames(before, after).size();
        int annotated = changedAnnotationNames(before, after).size();
        int methods = changedMethods(before, after).size();
        boolean model = watch.responseLocation != null && !watch.responseLocation.isBlank();
        var out = new StringBuilder("改动落在「").append(watch.observation).append("」相关代码");
        if (!model) {
            out.append("；这里不是响应模型");
        } else {
            out.append("；对应").append(locationLabel(watch));
        }
        out.append(changed == 0 ? "，未发现字段签名变化" : "，字段签名变化 " + changed + " 处");
        if (annotated > 0) out.append("，注解变化 ").append(annotated).append(" 处");
        if (methods > 0) out.append("，方法变化 ").append(methods).append(" 处");
        return out.append('。').toString();
    }

    private static List<String> impactPoints(Watch watch, SymbolState before, SymbolState after, String status) {
        if ("待核验".equals(status)) {
            return List.of("代码未能完整解析，无法确定具体改了哪些字段或行为，需要人工核验。");
        }
        Map<String, String> oldFields = before == null ? Map.of() : before.fields;
        Map<String, String> newFields = after == null ? Map.of() : after.fields;
        var points = new ArrayList<String>();
        boolean model = watch.responseLocation != null && !watch.responseLocation.isBlank();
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
        for (String name : changedAnnotationNames(before, after)) {
            String oldValue = (before == null ? Map.<String, String>of() : before.annotations).get(name);
            String newValue = (after == null ? Map.<String, String>of() : after.annotations).get(name);
            points.add("字段 " + name + " 的注解由 " + (oldValue == null ? "无" : oldValue)
                    + " 改为 " + (newValue == null ? "无" : newValue)
                    + (model ? "：序列化名或校验条件变化，调用方可能读不到该字段或收到 400。"
                             : "：请求字段的校验条件变化，原本可用的取值可能被拒绝。"));
        }
        var methods = changedMethods(before, after);
        if (!methods.isEmpty() && !model) {
            points.add("变化的成员方法：" + String.join("、", methods)
                    + "；请求校验或转换逻辑的改变可能让原本合法的请求失败，或改变返回值。");
        } else if (!methods.isEmpty()) {
            points.add("变化的成员方法：" + String.join("、", methods) + "；可能影响该模型的取值或序列化结果。");
        }
        if (points.isEmpty()) {
            points.add(model
                    ? "没有可提取的字段签名变化；如果代码确有改动，影响需要人工确认。"
                    : "该监控点不是响应模型，未提取到字段或方法差异；需结合代码位置和提交内容判断影响。");
        }
        return List.copyOf(points);
    }

    private static Set<String> changedAnnotationNames(SymbolState before, SymbolState after) {
        Map<String, String> oldAnnotations = before == null ? Map.of() : before.annotations;
        Map<String, String> newAnnotations = after == null ? Map.of() : after.annotations;
        var names = new LinkedHashSet<String>(oldAnnotations.keySet());
        names.addAll(newAnnotations.keySet());
        names.removeIf(name -> Objects.equals(oldAnnotations.get(name), newAnnotations.get(name)));
        return names;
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

    /** 类级只保留声明和字段行，行号仍按原文件对齐，便于模型引用变更行。 */
    private static String classText(String source, int startLine, int endLine) {
        String[] lines = Review.normalize(source).split("\n", -1);
        int start = Math.max(1, Math.min(startLine, lines.length));
        int end = Math.max(start, Math.min(endLine, lines.length));
        var kept = new ArrayList<String>();
        for (int line = start; line <= end; line++) {
            String value = lines[line - 1];
            String stripped = value.strip();
            if (stripped.isEmpty() || stripped.startsWith("*") || stripped.startsWith("/*")
                    || stripped.startsWith("//") || stripped.equals("}")) continue;
            kept.add(line + ": " + value);
        }
        String text = String.join("\n", kept);
        return text.length() <= 6000 ? text : text.substring(0, 6000) + "\n...（已截断）";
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
