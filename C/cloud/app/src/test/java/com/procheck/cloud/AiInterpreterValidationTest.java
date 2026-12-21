package com.procheck.cloud;

import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class AiInterpreterValidationTest {
    private final AiInterpreter interpreter = new AiInterpreter(null, null, null);

    @Test
    void acceptsGroundedOutputAndFiltersUnknownFields() {
        var alert = groundedAlert();
        var content = Values.map(
                "summary", "注释掉了 fileBase64 赋值",
                "impact_points", List.of("data.files[].fileBase64 不再返回"),
                "changes", List.of(Map.of("kind", "removed",
                        "code", ".fileBase64(encryptedData)", "meaning", "不再赋值")),
                "contract_fields", List.of("data.files[].fileBase64", "data.unknown"),
                "uncertainty", List.of("无法确认调用方"),
                "evidence", List.of(Map.of("line", 5,
                        "quote", "Map.of(\"fileName\", \"a\", \"fileBase64\", data);")));

        var result = interpreter.validate(alert, content);

        assertEquals("READY", result.get("aiStatus"));
        assertEquals(List.of("data.files[].fileBase64"), result.get("aiContractFields"));
        assertTrue(((List<?>) result.get("aiUncertainty")).stream()
                .anyMatch(value -> value.toString().contains("契约未登记")));
        assertEquals(1, ((List<?>) result.get("aiEvidence")).size());
    }

    @Test
    void rejectsEvidenceOutsideChangedLines() {
        var content = Values.map(
                "summary", "改了什么",
                "evidence", List.of(Map.of("line", 10, "quote", "x")));

        assertThrows(IllegalStateException.class, () -> interpreter.validate(groundedAlert(), content));
    }

    @Test
    void rejectsQuoteThatDoesNotMatchTheLine() {
        var content = Values.map(
                "summary", "改了什么",
                "evidence", List.of(Map.of("line", 5, "quote", "Map.of(\"other\", data);")));

        assertThrows(IllegalStateException.class, () -> interpreter.validate(groundedAlert(), content));
    }

    @Test
    void rejectsMissingSummary() {
        var content = Values.map("evidence", List.of(Map.of("line", 5,
                "quote", "Map.of(\"fileName\", \"a\", \"fileBase64\", data);")));

        assertThrows(IllegalStateException.class, () -> interpreter.validate(groundedAlert(), content));
    }

    @Test
    void downgradesConfidenceWhenRelatedContextIsMissing() {
        var alert = groundedAlert();
        alert.put("relatedContext", List.of(
                Map.of("file", "x/EVoucherFileVO.java", "symbol", "EVoucherFileVO",
                        "relation", "RESPONSE_MODEL", "status", "MISSING")));
        var content = Values.map(
                "summary", "改了赋值",
                "compatibility", "POTENTIALLY_BREAKING",
                "confidence", "HIGH",
                "evidence", List.of(Map.of("line", 5,
                        "quote", "Map.of(\"fileName\", \"a\", \"fileBase64\", data);")));

        var result = interpreter.validate(alert, content);

        assertEquals("PARTIAL", result.get("aiContextCoverage"));
        assertEquals("MEDIUM", result.get("aiConfidence"));
        assertEquals("POTENTIALLY_BREAKING", result.get("aiCompatibility"));
        assertTrue(((List<?>) result.get("aiUncertainty")).stream()
                .anyMatch(value -> value.toString().contains("关联代码未全部获取")));
    }

    @Test
    void keepsHighConfidenceWhenContextIsComplete() {
        var alert = groundedAlert();
        alert.put("relatedContext", List.of(
                Map.of("file", "x/EVoucherFileVO.java", "symbol", "EVoucherFileVO",
                        "relation", "RESPONSE_MODEL", "status", "OK", "text", "class EVoucherFileVO {}")));
        var content = Values.map(
                "summary", "改了赋值",
                "compatibility", "compatible",
                "confidence", "high",
                "evidence", List.of(Map.of("line", 5,
                        "quote", "Map.of(\"fileName\", \"a\", \"fileBase64\", data);")));

        var result = interpreter.validate(alert, content);

        assertEquals("FULL", result.get("aiContextCoverage"));
        assertEquals("HIGH", result.get("aiConfidence"));
        assertEquals("COMPATIBLE", result.get("aiCompatibility"));
    }

    private static Map<String, Object> groundedAlert() {
        String text = """
                void processVoucher() {
                    String data = "x";
                    Map.of("fileName", "a", "fileBase64", data);
                }
                """;
        return Values.map(
                "oldChangedLines", List.of(5),
                "newChangedLines", List.of(5),
                "beforeText", text,
                "afterText", text,
                "before", Map.of("startLine", 3),
                "after", Map.of("startLine", 3),
                "contractFields", Map.of("data.files[].fileBase64", "string"));
    }
}
