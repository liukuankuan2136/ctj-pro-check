package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.math.BigInteger;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.objects;

/** 解释已采集的目标 MySQL 表统计、索引元数据和执行计划。 */
final class MysqlPlanEvidence {
    private static final Set<String> RANGE_OR_BETTER = Set.of("system", "const", "eq_ref", "ref", "range");
    private static final Set<String> SCANS = Set.of("index", "all");
    private static final long TWO_GIGABYTES = 2_000_000_000L;
    private static final int BASIS_POINTS = 10_000;

    private MysqlPlanEvidence() {}

    static Verdict tableScale(Map<String, Object> material) {
        text(material, "mysqlVersion");
        text(material, "statisticsRef");
        text(material, "sizeMeasurementBasis");
        text(material, "rowCountBasis");
        try {
            Instant.parse(text(material, "measuredAt"));
        } catch (DateTimeParseException invalid) {
            throw Problem.bad("表统计时间必须是 ISO-8601 时间");
        }
        if (!flag(material, "targetTableMeasured")) {
            return uncovered("缺少目标 MySQL 的行数或容量统计");
        }
        long rows = counter(material, "rowCount");
        long bytes = counter(material, "tableBytes");
        String result = rows + " 行，" + bytes + " 字节";
        if (rows > 5_000_000 || bytes > TWO_GIGABYTES) {
            return new Verdict("HIT", "单表统计超过拆分评估阈值，请结合增长和跨分片成本核对：" + result);
        }
        return new Verdict("PASS", "单表统计未超过 500 万行或 2 GB 的评估阈值：" + result);
    }

    static Verdict varcharPrefix(Map<String, Object> material) {
        text(material, "mysqlVersion");
        text(material, "indexMetadataRef");
        if (!flag(material, "targetIndexObserved")) {
            return uncovered("缺少已生效的索引元数据");
        }
        if (!text(material, "columnType").equalsIgnoreCase("VARCHAR")) {
            return new Verdict("PASS", "已核对目标索引列不适用 VARCHAR 前缀口径");
        }
        if (!material.containsKey("prefixLength")) {
            return uncovered("索引元数据未提供前缀长度或全长状态");
        }
        if (material.get("prefixLength") == null) {
            return new Verdict("HIT", "目标 VARCHAR 索引未指定前缀长度");
        }
        long prefix = counter(material, "prefixLength");
        long declared = counter(material, "columnLength");
        if (prefix == 0 || declared == 0 || prefix > declared) {
            throw Problem.bad("无效的索引前缀长度或 VARCHAR 长度");
        }
        if (!flag(material, "prefixStudyComplete")) {
            return uncovered("缺少该前缀的区分度统计、覆盖范围或团队目标");
        }
        text(material, "selectivityRef");
        text(material, "targetPolicyRef");
        long rows = counter(material, "sampleRows");
        long distinct = counter(material, "distinctFullValues");
        long trimmed = counter(material, "distinctPrefixValues");
        long target = counter(material, "minimumSelectivityBasisPoints");
        if (trimmed > distinct || distinct > rows || target == 0 || target > BASIS_POINTS) {
            throw Problem.bad("索引统计计数或区分度目标无效");
        }
        if (rows == 0 || distinct == 0) {
            return uncovered("有效样本需包含可计数的非空字段值");
        }
        var prefixScore = BigInteger.valueOf(trimmed).multiply(BigInteger.valueOf(BASIS_POINTS));
        var fullScore = BigInteger.valueOf(distinct).multiply(BigInteger.valueOf(target));
        boolean acceptable = prefixScore.compareTo(fullScore) >= 0 && flag(material, "requiredQueriesCovered");
        String counts = "前缀区分值 " + trimmed + "/" + distinct + "，前缀 " + prefix + " 字符";
        return acceptable ? new Verdict("PASS", "前缀统计和查询覆盖满足登记目标：" + counts)
                : new Verdict("HIT", "索引前缀未满足区分度或查询覆盖目标：" + counts);
    }

    static Verdict accessLevel(Map<String, Object> material) {
        text(material, "mysqlVersion");
        text(material, "queryRef");
        text(material, "parameterSampleRef");
        text(material, "planRef");
        if (!flag(material, "targetPlanCaptured")) {
            return uncovered("缺少同一目标环境和代表参数下的实际 EXPLAIN 计划");
        }
        var belowRange = new ArrayList<String>();
        var specialized = new ArrayList<String>();
        var accesses = objects(material.get("tableAccesses"));
        for (var access : accesses) {
            String queryBlock = text(access, "queryBlock");
            String table = text(access, "table");
            String level = text(access, "accessType").toLowerCase(Locale.ROOT);
            long rows = counter(access, "tableRows");
            text(access, "interpretationRef");
            String detail = queryBlock + "/" + table + " 的 " + level + "（表计数 " + rows + "）";
            if (SCANS.contains(level)) {
                belowRange.add(detail);
            } else if (!RANGE_OR_BETTER.contains(level)) {
                specialized.add(detail);
            }
        }
        if (!belowRange.isEmpty()) {
            return new Verdict("HIT", "计划中访问级别低于 range：" + String.join("、", belowRange));
        }
        if (accesses.isEmpty() || !flag(material, "completePlan") || !specialized.isEmpty()) {
            return uncovered("缺少完整访问路径，或计划包含需要按目标版本单独解释的访问类型");
        }
        return new Verdict("PASS", "代表性计划的各表访问不低于 range，仍可按 ref 或 const 优化");
    }

    private static long counter(Map<String, Object> material, String field) {
        Object raw = material.get(field);
        if (raw instanceof Integer || raw instanceof Long) {
            long value = ((Number) raw).longValue();
            if (value >= 0) {
                return value;
            }
        }
        throw Problem.bad("证据字段必须是范围内的非负整数 " + field);
    }

    private static Verdict uncovered(String reason) { return new Verdict("NOT_COVERED", reason); }
}
