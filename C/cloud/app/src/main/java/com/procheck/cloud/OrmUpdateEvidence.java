package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.objects;

/** 基于实际 ORM 写入和独立读回，核对更新时间与部分更新边界。 */
final class OrmUpdateEvidence {
    private static final Set<String> PARTIAL_CASES = Set.of("CHANGE", "CLEAR", "CONCURRENT");

    private OrmUpdateEvidence() {}

    static Verdict updateTime(Map<String, Object> material) {
        if (!execution(material)) {
            return new Verdict("NOT_COVERED", "缺少完整的 ORM 更新执行轨迹");
        }
        text(material, "clockContractRef");
        String column = text(material, "timestampColumn");
        if (!Set.of("APPLICATION", "ORM_FILL", "DATABASE").contains(text(material, "timestampSource"))) {
            throw Problem.bad("无法识别更新时间来源");
        }
        boolean covered = false;
        var violations = new ArrayList<String>();
        for (var sample : objects(material.get("samples"))) {
            String reference = text(sample, "traceRef");
            if (!observed(sample) || !flag(sample, "businessValueChanged")
                    || !sample.keySet().containsAll(Set.of("timestampBefore", "timestampAfter", "clockWindowStart", "clockWindowEnd"))) {
                continue;
            }
            var lower = timestamp(sample, "clockWindowStart");
            var upper = timestamp(sample, "clockWindowEnd");
            if (lower.isAfter(upper)) {
                throw Problem.bad("更新时间采集窗口起止顺序错误");
            }
            if (!timestamp(sample, "timestampBefore").isBefore(lower)) {
                continue;
            }
            covered = true;
            if (sample.get("timestampAfter") == null) {
                violations.add(reference + " 持久化后 " + column + " 为空");
                continue;
            }
            var after = timestamp(sample, "timestampAfter");
            if (after.isBefore(lower) || after.isAfter(upper)) {
                violations.add(reference + " 持久化后 " + column + " 为 " + after + "，超出契约采集窗口");
            }
        }
        return outcome(violations, covered, "实际业务更新后的时间在当前时钟契约窗口内",
                "需要发生业务字段变化的真实写入、可区分的旧时间和独立读回");
    }

    static Verdict partialUpdate(Map<String, Object> material) {
        if (!execution(material)) {
            return new Verdict("NOT_COVERED", "缺少完整的 ORM 更新执行轨迹");
        }
        text(material, "fieldOwnershipRef");
        var allowedSystem = columns(material, "systemManagedColumns");
        var covered = new LinkedHashSet<String>();
        var violations = new ArrayList<String>();
        for (var sample : objects(material.get("samples"))) {
            String type = text(sample, "caseKind");
            if (!PARTIAL_CASES.contains(type)) {
                throw Problem.bad("无法识别部分更新用例 " + type);
            }
            String reference = text(sample, "traceRef");
            if (!observed(sample) || !flag(sample, "rowImageComplete")) {
                continue;
            }
            var before = image(sample, "before");
            var after = image(sample, "after");
            var requested = image(sample, "requestedValues");
            var concurrent = image(sample, "concurrentValues");
            if (!before.keySet().equals(after.keySet()) || !before.keySet().containsAll(requested.keySet())
                    || !before.keySet().containsAll(concurrent.keySet()) || requested.isEmpty()
                    || requested.keySet().stream().anyMatch(allowedSystem::contains)
                    || concurrent.keySet().stream().anyMatch(key -> requested.containsKey(key) || allowedSystem.contains(key))) {
                throw Problem.bad("部分更新的读回字段、请求列与并发列不一致");
            }
            boolean explicitClear = requested.entrySet().stream().anyMatch(entry ->
                    entry.getValue() == null && before.get(entry.getKey()) != null);
            boolean meaningfulRequest = requested.entrySet().stream().anyMatch(entry ->
                    !Objects.equals(entry.getValue(), before.get(entry.getKey())));
            boolean observedConcurrent = !concurrent.isEmpty() && concurrent.entrySet().stream().allMatch(entry ->
                    !Objects.equals(entry.getValue(), before.get(entry.getKey())));
            if (!meaningfulRequest || type.equals("CLEAR") != explicitClear
                    || (type.equals("CONCURRENT") ? !observedConcurrent : !concurrent.isEmpty())) {
                continue;
            }
            var setColumns = columns(sample, "observedSetColumns");
            if (setColumns.isEmpty()) {
                continue;
            }
            covered.add(type);
            var unrelated = new LinkedHashSet<>(setColumns);
            unrelated.removeAll(requested.keySet());
            unrelated.removeAll(allowedSystem);
            if (!unrelated.isEmpty()) {
                violations.add(reference + " 的实际 SET 包含非请求列 " + unrelated);
            }
            var expected = new LinkedHashMap<>(before);
            expected.putAll(concurrent);
            expected.putAll(requested);
            var mismatched = expected.entrySet().stream().filter(entry -> !allowedSystem.contains(entry.getKey())
                    && !Objects.equals(entry.getValue(), after.get(entry.getKey()))).map(Map.Entry::getKey).toList();
            if (!mismatched.isEmpty()) {
                violations.add(reference + " 持久化结果与字段契约不符 " + mismatched);
            }
        }
        return outcome(violations, covered.containsAll(PARTIAL_CASES), "部分更新、显式清空及交错写入的实际 SET 和读回结果符合字段契约",
                "需要常规部分更新、显式清空和先提交无关字段的交错写入三个有效用例");
    }

    private static boolean execution(Map<String, Object> material) {
        for (String field : List.of("jobId", "artifact", "ormVersion", "databaseVersion", "updateEntry", "fixtureRef")) {
            text(material, field);
        }
        return flag(material, "updateTraceComplete");
    }

    private static boolean observed(Map<String, Object> sample) {
        if (!(sample.get("affectedRows") instanceof Number rows) || !List.of(0, 1).contains(rows.intValue())
                || rows.doubleValue() != rows.intValue()) {
            throw Problem.bad("ORM 样例需要单行更新的实际影响行数");
        }
        return rows.intValue() == 1 && flag(sample, "committed") && flag(sample, "readOutsideWriteTransaction");
    }

    private static Instant timestamp(Map<String, Object> sample, String key) {
        try {
            return Instant.parse(text(sample, key));
        } catch (DateTimeParseException e) {
            throw Problem.bad("无效的 UTC 时间 " + key);
        }
    }

    private static Set<String> columns(Map<String, Object> data, String key) {
        var columns = new LinkedHashSet<String>();
        if (data.get(key) instanceof List<?> values && values.size() <= 256) {
            for (var value : values) {
                if (!(value instanceof String name) || !columnName(name) || !columns.add(name)) {
                    throw Problem.bad("SQL 列清单字段无效或重复 " + key);
                }
            }
            return columns;
        }
        throw Problem.bad("缺少 SQL 列清单 " + key);
    }

    private static Map<String, Object> image(Map<String, Object> sample, String key) {
        if (!(sample.get(key) instanceof Map<?, ?> fields) || fields.size() > 256) {
            throw Problem.bad("缺少结构化数据库列值 " + key);
        }
        var result = new LinkedHashMap<String, Object>();
        fields.forEach((name, value) -> {
            if (!(name instanceof String column) || !columnName(column)
                    || value != null && !(value instanceof String text && text.length() <= 2048)) {
                throw Problem.bad("数据库列值应统一为字符串或 SQL NULL " + key);
            }
            result.put(column, value);
        });
        return result;
    }

    private static boolean columnName(String name) {
        return !name.isBlank() && name.length() <= 128 && name.equals(name.strip());
    }

    private static Verdict outcome(List<String> violations, boolean covered, String pass, String gap) {
        if (!violations.isEmpty()) {
            return new Verdict("HIT", String.join("；", violations));
        }
        return covered ? new Verdict("PASS", pass) : new Verdict("NOT_COVERED", gap);
    }
}
