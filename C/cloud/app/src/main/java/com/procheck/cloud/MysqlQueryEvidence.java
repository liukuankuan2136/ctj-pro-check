package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.objects;

/** 从隔离 MySQL 查询样本和调用方记录核对 SQL 的空值与分页语义。 */
final class MysqlQueryEvidence {
    private MysqlQueryEvidence() {}

    static Verdict distinctNulls(Map<String, Object> material) {
        if (!observedTest(material)) {
            return uncovered("缺少实际 MySQL 测试和调用方结果记录");
        }
        text(material, "canonicalValueRef");
        String semantics = text(material, "nullTuplePolicy");
        if (!Set.of("EXCLUDE_NULL_TUPLES", "INCLUDE_NULL_TUPLES").contains(semantics)) {
            throw Problem.bad("应登记业务是否将含 NULL 的组计入结果");
        }
        var shapes = new HashSet<String>();
        var failures = new ArrayList<String>();
        for (var sample : objects(material.get("samples"))) {
            String key = text(sample, "caseKey");
            long width = count(sample, "columnCount");
            if (width == 0 || width > 20 || !(sample.get("tuples") instanceof List<?> rawRows)) {
                throw Problem.bad("计数样本需要指定列宽和元组");
            }
            var all = new HashSet<List<?>>();
            var nonNull = new HashSet<List<?>>();
            boolean sawNull = false;
            boolean sawDuplicate = false;
            for (Object raw : rawRows) {
                if (!(raw instanceof List<?> tuple) || tuple.size() != width
                        || tuple.stream().anyMatch(value -> value != null && !(value instanceof String))) {
                    throw Problem.bad("计数元组应包含约定宽度的规范化字符串及 NULL");
                }
                all.add(tuple);
                if (tuple.stream().anyMatch(Objects::isNull)) {
                    sawNull = true;
                } else {
                    sawDuplicate |= !nonNull.add(tuple);
                }
            }
            if (!sawNull || !sawDuplicate || nonNull.isEmpty()) {
                continue;
            }
            long sql = count(sample, "observedSqlCount");
            if (sql != nonNull.size()) {
                return uncovered("SQL 实测结果与样本元组的等价类不可比较：" + key);
            }
            shapes.add(width == 1 ? "SINGLE" : "COMPOSITE");
            long expected = semantics.equals("INCLUDE_NULL_TUPLES") ? all.size() : nonNull.size();
            long result = count(sample, "observedBusinessCount");
            if (result != expected) {
                failures.add(key + " 的业务计数 " + result + "，预期 " + expected);
            }
        }
        return verdict(failures, shapes.containsAll(Set.of("SINGLE", "COMPOSITE")),
                "缺少单列和多列的重复、非空及 NULL 样本", "MySQL 计数和调用方结果符合登记的 NULL 组契约");
    }

    static Verdict nullableSum(Map<String, Object> material) {
        if (!observedTest(material)) {
            return uncovered("缺少实际 MySQL SUM 及 Java 映射观察");
        }
        String nullablePolicy = text(material, "nullAggregatePolicy");
        if (!Set.of("PRESERVE_NULL", "MAP_TO_ZERO").contains(nullablePolicy)) {
            throw Problem.bad("应登记空聚合的 Java 映射契约");
        }
        var shapes = new HashSet<String>();
        var failures = new ArrayList<String>();
        for (var sample : objects(material.get("samples"))) {
            String key = text(sample, "caseKey");
            text(sample, "mappingTraceRef");
            long rows = count(sample, "selectedRows");
            long values = count(sample, "nonNullValues");
            if (values > rows) {
                throw Problem.bad("非空聚合样本数不能超过查询行数");
            }
            if (!sample.containsKey("observedSqlSum")) {
                continue;
            }
            BigDecimal sql = amount(sample, "observedSqlSum");
            if ((values == 0) != (sql == null)) {
                return uncovered("实测 SUM 与查询非空值数量不一致：" + key);
            }
            String outcome = text(sample, "mappedOutcome");
            if (outcome.equals("NULL_UNBOX") && sql == null) {
                failures.add(key + " 的 SQL SUM 为 NULL，调用方拆箱失败");
                continue;
            }
            if (!outcome.equals("RETURNED") || !sample.containsKey("mappedValue")) {
                continue;
            }
            shapes.add(rows == 0 ? "NO_ROWS" : values == 0 ? "ALL_NULL" : "VALUES");
            BigDecimal value = amount(sample, "mappedValue");
            BigDecimal expected = sql == null && nullablePolicy.equals("MAP_TO_ZERO") ? BigDecimal.ZERO : sql;
            boolean correct = expected == null ? value == null : value != null && expected.compareTo(value) == 0;
            if (!correct) {
                failures.add(key + " 的映射值为 " + value + "，预期 " + expected);
            }
        }
        return verdict(failures, shapes.containsAll(Set.of("NO_ROWS", "ALL_NULL", "VALUES")),
                "缺少无行、全 NULL 和有实际值三种完整映射记录", "SUM 的三类结果均符合调用方映射契约");
    }

    static Verdict zeroPagination(Map<String, Object> material) {
        if (!observedTest(material) || !flag(material, "completeQueryTrace")) {
            return uncovered("需要分页测试的完整关联查询轨迹");
        }
        var failures = new ArrayList<String>();
        var shapes = new HashSet<String>();
        for (var sample : objects(material.get("samples"))) {
            String key = text(sample, "caseKey");
            text(sample, "queryTraceRef");
            if (!(sample.get("statements") instanceof List<?> statements)
                    || !statements.stream().allMatch(statement -> "COUNT".equals(statement) || "PAGE".equals(statement))) {
                throw Problem.bad("分页轨迹需要按顺序标记 COUNT 和 PAGE 查询");
            }
            if (statements.isEmpty() || !"COUNT".equals(statements.get(0))) {
                continue;
            }
            long total = count(sample, "observedCount");
            long items = count(sample, "returnedItems");
            long limit = count(sample, "pageSize");
            if (limit == 0) {
                throw Problem.bad("分页大小必须为正整数");
            }
            if (total == 0) {
                shapes.add("ZERO");
                if (!statements.equals(List.of("COUNT")) || items != 0 || !flag(sample, "returnedCollection")) {
                    failures.add(key + " 的总数为零，但重复查询、访问分页数据或未返回空集合");
                }
            } else if (count(sample, "pageOffset") == 0 && statements.equals(List.of("COUNT", "PAGE"))
                    && flag(sample, "returnedCollection")
                    && items == Math.min(total, limit)) {
                shapes.add("NONZERO_FIRST_PAGE");
            }
        }
        return verdict(failures, shapes.containsAll(Set.of("ZERO", "NONZERO_FIRST_PAGE")),
                "缺少总数为零或非零首页的可比查询轨迹", "零计数只查询总数，非零首页执行数据查询并返回预期结果");
    }

    private static boolean observedTest(Map<String, Object> material) {
        text(material, "mysqlVersion");
        text(material, "jobId");
        text(material, "artifact");
        text(material, "dataFixtureRef");
        return flag(material, "executedInTargetMysql");
    }

    private static long count(Map<String, Object> data, String field) {
        var raw = data.get(field);
        if ((raw instanceof Integer || raw instanceof Long) && ((Number) raw).longValue() >= 0) {
            return ((Number) raw).longValue();
        }
        throw Problem.bad("测试字段必须是非负整数 " + field);
    }

    private static BigDecimal amount(Map<String, Object> sample, String key) {
        if (sample.get(key) == null) {
            return null;
        }
        try {
            return new BigDecimal(text(sample, key));
        } catch (NumberFormatException invalid) {
            throw Problem.bad("聚合金额必须使用十进制字符串 " + key);
        }
    }

    private static Verdict verdict(List<String> failures, boolean complete, String missing, String passed) {
        if (!failures.isEmpty()) {
            return new Verdict("HIT", String.join("、", failures.stream().limit(5).toList()));
        }
        return complete ? new Verdict("PASS", passed) : uncovered(missing);
    }

    private static Verdict uncovered(String reason) {
        return new Verdict("NOT_COVERED", reason);
    }
}
