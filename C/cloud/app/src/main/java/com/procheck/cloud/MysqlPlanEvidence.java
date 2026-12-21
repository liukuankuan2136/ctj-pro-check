package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.math.BigInteger;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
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
        if (!observedPlan(material)) {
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

    static Verdict sortOrder(Map<String, Object> material) {
        if (!observedPlan(material) || !flag(material, "orderAnalysisComplete")) {
            return uncovered("缺少 ORDER BY、过滤条件或实际计划的完整分析");
        }
        text(material, "predicateRef");
        var requested = orderTerms(material, "queryOrder");
        if (requested.isEmpty()) {
            return uncovered("缺少目标查询实际生效的排序列和方向");
        }
        if (flag(material, "extraSort")) {
            long rows = counter(material, "rowsSorted");
            if (flag(material, "approvedSmallSort")) {
                String approval = text(material, "sortApprovalRef");
                long limit = counter(material, "approvedRowsLimit");
                if (rows <= limit) {
                    return new Verdict("PASS", "经核准的代表查询允许额外排序 " + rows + "/" + limit + " 行：" + approval, true);
                }
                return new Verdict("HIT", "实际额外排序 " + rows + " 行，超过批准范围 " + limit + " 行");
            }
            return new Verdict("HIT", "实际计划额外排序 " + rows + " 行，需核对索引列序、方向及过滤条件");
        }
        if (!flag(material, "indexOrderObserved")) {
            return uncovered("无额外排序，但材料尚不能核对排序如何由索引提供");
        }
        text(material, "effectiveIndexRef");
        var effective = orderTerms(material, "effectiveIndexOrder");
        if (effective.size() < requested.size() || !effective.subList(0, requested.size()).equals(requested)) {
            return uncovered("计划与扣除固定等值列和扫描方向后的有效索引顺序不一致");
        }
        return new Verdict("PASS", "实际计划按有效索引列序和方向满足 ORDER BY，无额外排序");
    }

    static Verdict coveringIndex(Map<String, Object> material) {
        if (!observedPlan(material) || !flag(material, "representativeHotPath")
                || !flag(material, "coverageObservationComplete")) {
            return uncovered("缺少代表性热路径及实际回表观察");
        }
        text(material, "projectionRef");
        text(material, "filterColumnsRef");
        text(material, "indexCostRef");
        boolean covering = flag(material, "coveringAccess");
        long lookups = counter(material, "baseTableLookups");
        if (covering) {
            text(material, "effectiveIndexRef");
            return lookups == 0 ? new Verdict("PASS", "计划与观察一致，投影和过滤由覆盖索引提供，回表次数为 0")
                    : uncovered("计划标记覆盖访问，但报告中仍记录回表，需核对查询块或采样范围");
        }
        return lookups > 0 ? new Verdict("HIT", "代表查询实际回表 " + lookups + " 次，需核对覆盖索引成本")
                : uncovered("未观察到回表，当前样本尚不能证明存在覆盖索引");
    }

    static Verdict compositeOrder(Map<String, Object> material) {
        if (!observedPlan(material) || !flag(material, "compositeStudyComplete")) {
            return uncovered("需要复合索引列序、相同样本选择性和代表访问路径");
        }
        text(material, "effectiveIndexRef");
        text(material, "predicateDistributionRef");
        text(material, "selectivityRef");
        long sample = counter(material, "sampleRows");
        var columns = objects(material.get("orderedColumns"));
        if (sample == 0 || columns.size() < 2) {
            return uncovered("没有足以比较的复合索引样本");
        }
        var distinct = new HashMap<String, Long>();
        for (var column : columns) {
            String name = text(column, "column");
            long count = counter(column, "distinctValues");
            if (count > sample || distinct.putIfAbsent(name, count) != null) {
                throw Problem.bad("复合索引列重复或区分值超出共同样本数");
            }
        }
        String leading = text(columns.get(0), "column");
        long count = distinct.get(leading);
        long highest = distinct.values().stream().mapToLong(Long::longValue).max().orElseThrow();
        if (highest == 0) {
            return uncovered("样本未提供可比较的有效区分值");
        }
        if (count == highest) {
            return new Verdict("PASS", "索引首列 " + leading + " 的区分值达到共同样本中的最高值 " + highest);
        }
        if (flag(material, "approvedOrderTradeoff")) {
            String approval = text(material, "orderDecisionRef");
            text(material, "comparisonPlanRef");
            return new Verdict("PASS", "首列选择性较低，但已按左前缀、过滤或排序成本核准列序：" + approval, true);
        }
        return new Verdict("HIT", "首列 " + leading + " 的区分值 " + count + " 低于样本最高值 " + highest
                + "，缺少已批准的列序取舍");
    }

    private record OrderTerm(String column, String direction) {}

    private static List<OrderTerm> orderTerms(Map<String, Object> material, String field) {
        return objects(material.get(field)).stream().map(term -> {
            String direction = text(term, "direction").toUpperCase(Locale.ROOT);
            if (!Set.of("ASC", "DESC").contains(direction)) {
                throw Problem.bad("实际索引排序方向必须是 ASC 或 DESC");
            }
            return new OrderTerm(text(term, "column"), direction);
        }).toList();
    }

    private static boolean observedPlan(Map<String, Object> material) {
        text(material, "mysqlVersion");
        text(material, "queryRef");
        text(material, "parameterSampleRef");
        text(material, "planRef");
        return flag(material, "targetPlanCaptured");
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
