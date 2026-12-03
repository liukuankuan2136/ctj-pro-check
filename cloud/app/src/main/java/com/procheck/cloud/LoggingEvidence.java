package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.time.LocalDate;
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
