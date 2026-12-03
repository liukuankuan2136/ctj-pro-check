package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.number;
import static com.procheck.cloud.Values.objects;
import static com.procheck.cloud.Values.str;

/** 读取可信采集方提交的日志配置、文件清单及单事件输出。 */
final class LoggingEvidence {
    private LoggingEvidence() {}

    static Verdict retention(Map<String, Object> material) {
        text(material, "configurationRef");
        if (!observed(material)) {
            return uncovered("需要实测日志文件和滚动归档，现有材料仅说明声明配置");
        }
        text(material, "inventoryRef");
        boolean complete = flag(material, "inventoryComplete");
        String app = fileName(material, "applicationName");
        String active = fileName(material, "activeFileName");
        String directory = text(material, "activeDirectory").replaceAll("/+$", "");
        long days = number(material, "observedRetentionDays");
        if (days < 0) {
            throw Problem.bad("日志保留天数不能为负数");
        }
        var archives = fileNames(material, "archiveFileNames");
        var violations = new ArrayList<String>();
        if (!active.equals(app + ".log")) {
            violations.add("活动日志名应为 " + app + ".log");
        }
        String prefix = app + ".log.";
        for (String archive : archives) {
            if (!archive.startsWith(prefix) || !archiveDay(archive.substring(prefix.length()))) {
                violations.add("归档名未使用应用日志名与 yyyy-MM-dd 日期：" + archive);
            }
        }
        boolean customDirectory = !directory.equals("/home/admin/" + app + "/logs");
        String approval = customDirectory ? str(material, "directoryApprovalRef") : null;
        if (customDirectory && (approval == null || approval.isBlank())) {
            violations.add("实际日志目录缺少被批准的部署例外");
        }
        if (complete && days < 15) {
            violations.add("实测保留 " + days + " 天，低于 15 天");
        }
        if (!violations.isEmpty()) {
            return new Verdict("HIT", String.join("。", violations));
        }
        if (!complete || archives.isEmpty()) {
            return uncovered("文件清单或保留天数不足以确认实际归档");
        }
        return new Verdict("PASS", "已核对活动日志、滚动命名及至少 15 天留存", customDirectory);
    }

    static Verdict extensionFileNames(Map<String, Object> material) {
        text(material, "configurationRef");
        if (!observed(material)) {
            return uncovered("需要目标环境生成的扩展日志文件清单");
        }
        text(material, "inventoryRef");
        text(material, "registeredTypesRef");
        String app = fileName(material, "applicationName");
        Set<String> registered = fileNames(material, "registeredTypes");
        var samples = objects(material.get("files"));
        if (registered.isEmpty() || samples.isEmpty()) {
            return uncovered("缺少已登记的日志类型或实际文件");
        }
        var invalid = new ArrayList<String>();
        for (var sample : samples) {
            String name = fileName(sample, "fileName");
            String type = fileName(sample, "logType");
            String usage = fileName(sample, "logName");
            if (!registered.contains(type) || !name.equals(app + "_" + type + "_" + usage + ".log")) {
                invalid.add(name);
            }
        }
        if (!invalid.isEmpty()) {
            return new Verdict("HIT", "扩展日志文件名未体现登记的应用、类型或用途：" + String.join("、", invalid));
        }
        return flag(material, "inventoryComplete") ? new Verdict("PASS", "扩展日志文件名均与登记的应用、类型及用途相符")
                : uncovered("现有扩展日志清单不完整");
    }

    static Verdict repeatedEvent(Map<String, Object> material) {
        text(material, "effectiveLoggerGraphRef");
        text(material, "controlledEventRef");
        String event = text(material, "eventId");
        if (!flag(material, "singleEmissionVerified")) {
            return uncovered("无法确认输出记录来自同一次独立日志事件");
        }
        var seen = new HashSet<String>();
        var records = new HashSet<Delivery>();
        var repeated = new HashSet<String>();
        for (var observation : objects(material.get("deliveries"))) {
            String target = text(observation, "destinationKey");
            String location = text(observation, "recordRef");
            if (!records.add(new Delivery(target, location))) {
                throw Problem.bad("同一输出位置被重复提交");
            }
            if (event.equals(text(observation, "eventId")) && !seen.add(target)) {
                repeated.add(target);
            }
        }
        if (!repeated.isEmpty()) {
            return new Verdict("HIT", "同一日志事件重复写入目标：" + repeated.stream().sorted().toList());
        }
        if (!flag(material, "observationsComplete") || seen.isEmpty()) {
            return uncovered("日志事件出现位置或生效链路观测不完整");
        }
        if (flag(material, "additivityEnabled") && (str(material, "distinctDestinationsRef") == null
                || str(material, "distinctDestinationsRef").isBlank())) {
            return uncovered("日志继承开启时需要独立输出目标的设计依据");
        }
        return new Verdict("PASS", "同一事件在各目标各输出一次");
    }

    static Verdict sensitiveOperationRetention(Map<String, Object> material) {
        text(material, "operationsPolicyRef");
        text(material, "classifiedScopeRef");
        if (!flag(material, "applicabilityConfirmed") || !observed(material)) {
            return uncovered("需要合规负责人确认适用范围及目标环境归档材料");
        }
        text(material, "inventoryRef");
        if (!flag(material, "archiveWindowVerified")) {
            return uncovered("日志归档清单不足以验证实际留存窗口");
        }
        long months = Math.max(6L, count(material, "policyRetentionMonths"));
        if (months > 1200) {
            throw Problem.bad("策略留存月份超出支持范围");
        }
        var end = timestamp(material, "archiveObservedThrough");
        var oldest = timestamp(material, "oldestContinuousArchive");
        if (oldest.isAfter(end)) {
            throw Problem.bad("最早归档时间晚于观察截止时间");
        }
        Instant cutoff;
        try {
            var zone = ZoneId.of(text(material, "policyTimeZone"));
            cutoff = end.atZone(zone).minusMonths(months).toInstant();
        } catch (java.time.DateTimeException invalid) {
            throw Problem.bad("留存策略的时区或观察截止时间无效");
        }
        var failures = new ArrayList<String>();
        if (oldest.isAfter(cutoff)) {
            failures.add("连续归档未达到策略 " + months + " 个月，应覆盖至 " + cutoff);
        }
        String primary = text(material, "primaryArchiveNode");
        text(material, "backupInventoryRef");
        boolean restoreSample = false;
        boolean independentCopy = false;
        for (var backup : objects(material.get("backupCopies"))) {
            String target = text(backup, "nodeKey");
            text(backup, "backupRef");
            if (primary.equals(target) || !flag(backup, "verifiedCompleteCopy")) {
                continue;
            }
            independentCopy = true;
            String restore = text(backup, "restoreOutcome");
            switch (restore) {
                case "PASSED" -> {
                    text(backup, "restoreRef");
                    restoreSample = true;
                }
                case "FAILED" -> {
                    text(backup, "restoreRef");
                    failures.add("独立归档 " + target + " 的恢复抽检失败");
                }
                case "MISSING" -> { }
                default -> throw Problem.bad("无法识别日志恢复抽检结果");
            }
        }
        boolean completeBackups = flag(material, "backupTopologyComplete");
        if (!independentCopy && completeBackups) {
            failures.add("已核查备份拓扑，缺少异机的完整备份");
        }
        boolean accessRead = flag(material, "accessControlObserved");
        if (accessRead) {
            text(material, "accessControlRef");
            if (!flag(material, "accessMatchesPolicy")) {
                failures.add("归档访问权限与已生效的适用策略不一致");
            }
        }
        if (!failures.isEmpty()) {
            return new Verdict("HIT", String.join("。", failures));
        }
        if (!completeBackups || !restoreSample || !accessRead) {
            return uncovered("缺少完整备份拓扑、恢复抽检或生效访问控制证据");
        }
        return new Verdict("PASS", "连续归档满足 " + months + " 个月，异机备份、恢复抽检和访问控制均有依据");
    }

    static Verdict productionVolume(Map<String, Object> material) {
        text(material, "effectiveLevelsRef");
        if (!text(material, "observationMethod").equals("LIVE") || !flag(material, "productionScopeConfirmed")) {
            return uncovered("需要目标生产范围的生效级别及实际日志事件采样");
        }
        text(material, "samplingRef");
        text(material, "diskBudgetRef");
        text(material, "infoPolicyRef");
        var failures = new ArrayList<String>();
        long debug = count(material, "debugEvents");
        if (debug > 0) {
            failures.add("生产范围观察到 " + debug + " 条 DEBUG 日志");
        }
        long emitted = count(material, "sampleBytes");
        long budget = count(material, "budgetSampleBytes");
        if (budget == 0) {
            throw Problem.bad("同采样周期日志字节预算必须为正整数");
        }
        if (emitted > budget) {
            failures.add("采样输出 " + emitted + " 字节超过同周期磁盘预算 " + budget + " 字节");
        }
        if (!flag(material, "infoSelectionRespected")) {
            failures.add("实际 INFO 采样包含登记策略之外的事件");
        }
        var end = timestamp(material, "sampleEndedAt");
        boolean missingWarnRecord = false;
        for (var temporary : objects(material.get("temporaryWarn"))) {
            String name = text(temporary, "changeRef");
            text(temporary, "ownerRef");
            var removal = timestamp(temporary, "removalDueAt");
            long warn = count(temporary, "sampleBytes");
            long cap = count(temporary, "approvedSampleBytes");
            if (warn > cap) {
                failures.add("临时 WARN 超出已登记采样配额：" + name);
            }
            boolean removed = flag(temporary, "removalVerified");
            if (removed) {
                text(temporary, "removalVerificationRef");
            } else if (!end.isBefore(removal) && Boolean.TRUE.equals(temporary.get("observedStillActive"))) {
                text(temporary, "continuedObservationRef");
                failures.add("实际观察到临时 WARN 到期后仍生效：" + name);
            } else {
                missingWarnRecord = true;
            }
        }
        if (!failures.isEmpty()) {
            return new Verdict("HIT", String.join("。", failures));
        }
        if (!flag(material, "samplesComplete") || flag(material, "effectiveDebugEnabled")
                || missingWarnRecord) {
            return uncovered("需要完整日志样本、可确认的 DEBUG 生效状态及临时 WARN 撤销验证");
        }
        return new Verdict("PASS", "生效级别、代表性日志输出、磁盘预算和临时 WARN 撤销均已核对");
    }

    private static Instant timestamp(Map<String, Object> material, String field) {
        try {
            return Instant.parse(text(material, field));
        } catch (DateTimeParseException e) {
            throw Problem.bad("日志观察时间必须使用 ISO-8601：" + field);
        }
    }

    private static long count(Map<String, Object> data, String field) {
        var raw = data.get(field);
        if ((raw instanceof Integer || raw instanceof Long) && ((Number) raw).longValue() >= 0) {
            return ((Number) raw).longValue();
        }
        throw Problem.bad("日志证据字段必须是非负整数 " + field);
    }

    private record Delivery(String destination, String location) {}

    private static boolean observed(Map<String, Object> material) {
        return Set.of("LIVE", "CONTROLLED_ROLLOVER").contains(text(material, "observationMethod"));
    }

    private static boolean archiveDay(String value) {
        if (!value.matches("[0-9]{4}-[0-9]{2}-[0-9]{2}")) {
            return false;
        }
        try {
            LocalDate.parse(value);
            return true;
        } catch (DateTimeParseException invalid) {
            return false;
        }
    }

    private static Set<String> fileNames(Map<String, Object> data, String key) {
        if (!(data.get(key) instanceof java.util.List<?> rows)) {
            throw Problem.bad("缺少或无效的日志名称列表 " + key);
        }
        var result = new HashSet<String>();
        for (var row : rows) {
            if (!(row instanceof String)) {
                throw Problem.bad("日志名称列表需要非空字符串 " + key);
            }
            result.add(fileName(Map.of(key, row), key));
        }
        return result;
    }

    private static String fileName(Map<String, Object> data, String key) {
        String name = text(data, key);
        if (name.contains("/") || name.contains("\\") || name.equals(".") || name.equals("..")) {
            throw Problem.bad("证据字段只接受文件名或登记名称 " + key);
        }
        return name;
    }

    private static Verdict uncovered(String reason) {
        return new Verdict("NOT_COVERED", reason);
    }
}
