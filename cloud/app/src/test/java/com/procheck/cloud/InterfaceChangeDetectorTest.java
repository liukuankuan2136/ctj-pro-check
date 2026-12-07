package com.procheck.cloud;

import com.procheck.engine.InterfaceChangeDetector;
import com.procheck.engine.InterfaceChangeDetector.Watch;
import com.procheck.engine.Review;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class InterfaceChangeDetectorTest {
    private static final String PATH = "src/Vo.java";
    private static final String BEFORE = """
            package p;
            public class Vo {
                private Integer status;
                public int value() {
                    return 1;
                }
            }
            """;
    private static final String AFTER = """
            package p;
            public class Vo {
                private String status;
                public int value() {
                    return 2;
                }
            }
            """;

    private static final String ANNOTATED_BEFORE = """
            package p;
            public class Vo {
                private Integer entryStatus;
                private String status;
            }
            """;
    private static final String ANNOTATED_AFTER = """
            package p;
            public class Vo {
                @JsonProperty("entry_status")
                private Integer entryStatus;
                private String status;
            }
            """;

    @Test
    void emitsProductContractAndGenericAttributes() {
        var watch = new Watch(PATH, "Vo", "响应模型", "data", "响应主体 data",
                Map.of("票种核验", "待核验"));
        var detector = new InterfaceChangeDetector("api.x", "1", "T1", "GET /x",
                "接口 X", "prod-a", "产品甲", List.of(watch));

        Map<String, Object> alert = scan(detector);

        assertEquals("prod-a", alert.get("productId"));
        assertEquals("产品甲", alert.get("productName"));
        assertEquals("接口 X", alert.get("interfaceTitle"));
        assertEquals("响应主体 data", alert.get("responseLocationLabel"));
        assertEquals(Map.of("票种核验", "待核验"), alert.get("attributes"));
        assertFalse(alert.containsKey("voucherTypeStatus"));
        assertTrue(String.valueOf(alert.get("impact")).contains("响应主体 data"));
        @SuppressWarnings("unchecked")
        var fields = (List<Map<String, Object>>) alert.get("fields");
        assertEquals(List.of(Map.of("name", "status", "before", "Integer", "after", "String")), fields);
    }

    @Test
    void keepsOldConstructorWorking() {
        var watch = new Watch(PATH, "Vo", "响应模型", "data");
        var detector = new InterfaceChangeDetector("api.x", "1", "T1", "GET /x", List.of(watch));

        Map<String, Object> alert = scan(detector);

        assertNull(alert.get("productId"));
        assertNull(alert.get("interfaceTitle"));
        assertFalse(alert.containsKey("attributes"));
        assertTrue(String.valueOf(alert.get("impact")).contains("响应位置 data"));
    }

    @Test
    void emitsMethodTextChangedLinesAndContractFields() {
        var watch = new Watch(PATH, "Vo#value", "方法体", null);
        var detector = new InterfaceChangeDetector("api.x", "1", "T1", "GET /x",
                "接口 X", "prod-a", "产品甲", List.of(watch),
                Map.of("data.files[].fileBase64", "string"));

        Map<String, Object> alert = scan(detector, 5);

        assertTrue(String.valueOf(alert.get("beforeText")).contains("return 1;"));
        assertTrue(String.valueOf(alert.get("afterText")).contains("return 2;"));
        assertEquals(List.of(5), alert.get("oldChangedLines"));
        assertEquals(List.of(5), alert.get("newChangedLines"));
        assertEquals(Map.of("data.files[].fileBase64", "string"), alert.get("contractFields"));
    }

    @Test
    void reportsFieldAnnotationChanges() {
        var watch = new Watch(PATH, "Vo", "响应模型", "data");
        var detector = new InterfaceChangeDetector("api.x", "1", "T1", "GET /x",
                "接口 X", "prod-a", "产品甲", List.of(watch));

        Map<String, Object> alert = scan(detector, 3, ANNOTATED_BEFORE, ANNOTATED_AFTER);

        @SuppressWarnings("unchecked")
        var annotations = (List<Map<String, Object>>) alert.get("fieldAnnotations");
        assertEquals(1, annotations.size());
        assertEquals("entryStatus", annotations.get(0).get("name"));
        assertNull(annotations.get(0).get("before"));
        assertTrue(String.valueOf(annotations.get(0).get("after")).contains("JsonProperty"));
        assertTrue(String.valueOf(alert.get("impact")).contains("注解变化 1 处"));
        assertTrue(((List<?>) alert.get("impactPoints")).stream()
                .anyMatch(point -> point.toString().contains("序列化名或校验条件")));
    }

    @Test
    void includesRelatedContextAndMarksMissingSymbols() {
        var watch = new Watch(PATH, "Vo#value", "方法体", null);
        var detector = new InterfaceChangeDetector("api.x", "1", "T1", "GET /x",
                "接口 X", "prod-a", "产品甲", List.of(watch), Map.of(),
                List.of(new InterfaceChangeDetector.Related("src/Vo.java", "Vo", "RESPONSE_MODEL"),
                        new InterfaceChangeDetector.Related("src/Gone.java", "Gone", "CALLER")));

        Map<String, Object> alert = scan(detector, 5);

        @SuppressWarnings("unchecked")
        var context = (List<Map<String, Object>>) alert.get("relatedContext");
        assertEquals(2, context.size());
        assertEquals("OK", context.get(0).get("status"));
        assertTrue(String.valueOf(context.get(0).get("text")).contains("class Vo"));
        assertEquals("MISSING", context.get(1).get("status"));
    }

    @Test
    void reportsMethodChangesForClassLevelWatch() {
        var watch = new Watch(PATH, "Vo", "请求结构", null);
        var detector = new InterfaceChangeDetector("api.x", "1", "T1", "GET /x",
                "接口 X", "prod-a", "产品甲", List.of(watch));

        Map<String, Object> alert = scan(detector, 5, METHOD_BEFORE, METHOD_AFTER);

        @SuppressWarnings("unchecked")
        var methods = (List<String>) alert.get("methodChanges");
        assertEquals(List.of("value/0"), methods);
        // 行号必须保留原文件行号，否则模型引用会和 diff 错位。
        assertTrue(String.valueOf(alert.get("beforeText")).contains("4:         return 1;"),
                String.valueOf(alert.get("beforeText")));
        assertTrue(String.valueOf(alert.get("afterText")).contains("4:         return 2;"),
                String.valueOf(alert.get("afterText")));
    }

    @Test
    void reportsRequestFieldValidationAnnotation() {
        var watch = new Watch(PATH, "Vo", "请求结构", null);
        var detector = new InterfaceChangeDetector("api.x", "1", "T1", "GET /x",
                "接口 X", "prod-a", "产品甲", List.of(watch));

        Map<String, Object> alert = scan(detector, 3, REQUEST_BEFORE, REQUEST_AFTER);

        @SuppressWarnings("unchecked")
        var annotations = (List<Map<String, Object>>) alert.get("fieldAnnotations");
        assertEquals(1, annotations.size());
        assertEquals("filter", annotations.get(0).get("name"));
        assertTrue(String.valueOf(alert.get("impactPoints")).contains("原本可用的取值可能被拒绝"));
    }

    private static final String METHOD_BEFORE = """
            package p;
            public class Vo {
                public int value() {
                    return 1;
                }
            }
            """;
    private static final String METHOD_AFTER = """
            package p;
            public class Vo {
                public int value() {
                    return 2;
                }
            }
            """;
    private static final String REQUEST_BEFORE = """
            package p;
            public class Vo {
                @NotNull("required")
                private Integer filter;
            }
            """;
    private static final String REQUEST_AFTER = """
            package p;
            public class Vo {
                @NotNull("required")
                @Range(min = 1, max = 2)
                private Integer filter;
            }
            """;

    @SuppressWarnings("unchecked")
    private static Map<String, Object> scan(InterfaceChangeDetector detector) {
        return scan(detector, 3);
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> scan(InterfaceChangeDetector detector, int line) {
        return scan(detector, line, BEFORE, AFTER);
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> scan(InterfaceChangeDetector detector, int line,
                                            String before, String after) {
        var change = new Review.Change(PATH, PATH, "MODIFIED", Set.of(line), Set.of(line));
        var git = new TestSnapshot("b", "h", Map.of(PATH, before), Map.of(PATH, after), List.of(change));
        var module = new Review.Module("root", "", Set.of("JAVA"));
        var input = new Review.Input(git, module, List.of(change), List.of(PATH),
                Set.of(), Map.of(), List.of(module));
        return detector.scan(input).summaries().get("interfaceAlerts").get(0);
    }

    private record TestSnapshot(String base, String head,
                                Map<String, String> baseFiles, Map<String, String> headFiles,
                                List<Review.Change> changes) implements Review.Snapshot {
        @Override public List<String> paths(String revision) {
            return List.copyOf(files(revision).keySet());
        }
        @Override public Optional<String> read(String revision, String path) {
            return Optional.ofNullable(files(revision).get(path));
        }
        @Override public String commitFor(String path, int line) { return head; }
        @Override public String commitForFile(String path) { return head; }
        private Map<String, String> files(String revision) {
            return base.equals(revision) ? baseFiles : headFiles;
        }
    }
}
