package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.time.DateTimeException;
import java.time.LocalDate;
import java.time.Year;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.EnumSet;
import java.util.HashSet;
import java.util.List;
import java.util.Map;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.objects;

/** 按公历历法和登记的业务约定核对 CI 提交的固定日期测试记录。 */
final class CalendarEvidence {
    private enum YearCase { COMMON, LEAP, CENTURY_COMMON, CENTURY_LEAP }

    private CalendarEvidence() {}

    static Verdict yearLength(Map<String, Object> material) {
        if (!observedWithFixedClock(material)) {
            return new Verdict("NOT_COVERED", "缺少固定时钟下的实际日历测试");
        }
        String operation = text(material, "operation");
        if (!List.of("YEAR_LENGTH", "ANNIVERSARY").contains(operation)) {
            throw Problem.bad("日历证据须区分公历年长和跨年周年运算");
        }
        var categories = EnumSet.noneOf(YearCase.class);
        var failures = new ArrayList<String>();
        boolean spansLeapDay = false;
        for (var sample : samples(material)) {
            String key = text(sample, "caseKey");
            LocalDate input = date(sample, "inputDate");
            if ("YEAR_LENGTH".equals(operation)) {
                int expected = input.lengthOfYear();
                int actual = integer(sample, "observedDays");
                categories.add(yearCase(input.getYear()));
                if (expected != actual) {
                    failures.add(key + " 实测 " + actual + " 天，公历年长 " + expected + " 天");
                }
                continue;
            }
            if (isLeapDay(input)) {
                // 闰日的周年由业务规则另行决定，避免给同一失败派发两次待办。
                continue;
            }
            LocalDate expected = anniversary(sample, input);
            LocalDate actual = date(sample, "observedDate");
            if (expected.getYear() - input.getYear() == 1) {
                categories.add(yearCase(input.getYear()));
                spansLeapDay |= ChronoUnit.DAYS.between(input, expected) == 366;
            }
            if (!expected.equals(actual)) {
                failures.add(key + " 实测 " + actual + "，公历周年 " + expected);
            }
        }
        var missing = EnumSet.allOf(YearCase.class);
        missing.removeAll(categories);
        boolean complete = missing.isEmpty() && ("YEAR_LENGTH".equals(operation) || spansLeapDay);
        return conclude(failures, complete, "需要平年、闰年、整百平年和四百年闰年的样本，周年还须覆盖跨闰日",
                "已核对固定日期的公历年长或周年计算");
    }

    static Verdict leapDay(Map<String, Object> material) {
        if (!observedWithFixedClock(material)) {
            return new Verdict("NOT_COVERED", "缺少固定时钟下的实际闰日周年测试");
        }
        if (material.get("policyRef") == null || material.get("leapDayPolicy") == null) {
            return new Verdict("NOT_COVERED", "缺少闰日周年的业务约定与依据");
        }
        text(material, "policyRef");
        String policy = text(material, "leapDayPolicy");
        if (!List.of("FEBRUARY_END", "MARCH_START", "SPECIFIED_DATE").contains(policy)) {
            throw Problem.bad("闰日周年策略应登记月底、次日或契约指定日期");
        }
        var failures = new ArrayList<String>();
        boolean applicable = false;
        for (var sample : samples(material)) {
            String key = text(sample, "caseKey");
            LocalDate input = date(sample, "inputDate");
            LocalDate anniversary = anniversary(sample, input);
            if (!isLeapDay(input) || anniversary.isLeapYear()) {
                continue;
            }
            LocalDate expected = switch (policy) {
                case "FEBRUARY_END" -> anniversary;
                case "MARCH_START" -> anniversary.plusDays(1);
                default -> date(sample, "contractDate");
            };
            if (expected.getYear() != anniversary.getYear()) {
                throw Problem.bad("业务指定日期须在闰日周年的目标年份");
            }
            applicable = true;
            LocalDate actual = date(sample, "observedDate");
            if (!expected.equals(actual)) {
                failures.add(key + " 实测 " + actual + "，业务约定 " + expected);
            }
        }
        return conclude(failures, applicable, "缺少 2 月 29 日跨到目标平年的实际样本",
                "闰日周年结果符合登记的业务约定");
    }

    private static boolean observedWithFixedClock(Map<String, Object> material) {
        for (String field : List.of("jobId", "artifact", "jdkVersion", "testCase", "scenario", "inputBoundary", "assertion")) {
            text(material, field);
        }
        return flag(material, "executed") && flag(material, "fixedClock");
    }

    private static List<Map<String, Object>> samples(Map<String, Object> material) {
        var rows = objects(material.get("samples"));
        var ids = new HashSet<String>();
        for (var row : rows) {
            if (!ids.add(text(row, "caseKey"))) {
                throw Problem.bad("日历测试样本编号重复");
            }
            text(row, "observationRef");
        }
        return rows;
    }

    private static LocalDate anniversary(Map<String, Object> sample, LocalDate date) {
        int years = integer(sample, "yearDelta");
        if (years == 0) {
            throw Problem.bad("周年测试需要非零的跨年年数");
        }
        try {
            return date.plusYears(years);
        } catch (DateTimeException e) {
            throw Problem.bad("周年测试结果超出公历日期范围");
        }
    }

    private static LocalDate date(Map<String, Object> data, String field) {
        try {
            return LocalDate.parse(text(data, field));
        } catch (DateTimeException e) {
            throw Problem.bad("日历证据需要有效的 ISO 日期 " + field);
        }
    }

    private static int integer(Map<String, Object> data, String field) {
        if (data.get(field) instanceof Integer number) {
            return number;
        }
        throw Problem.bad("日历证据字段必须是整数 " + field);
    }

    private static boolean isLeapDay(LocalDate input) {
        return input.getMonthValue() == 2 && input.getDayOfMonth() == 29;
    }

    private static YearCase yearCase(int year) {
        if (year % 100 == 0) {
            return Year.isLeap(year) ? YearCase.CENTURY_LEAP : YearCase.CENTURY_COMMON;
        }
        return Year.isLeap(year) ? YearCase.LEAP : YearCase.COMMON;
    }

    private static Verdict conclude(List<String> failures, boolean complete, String gap, String success) {
        if (!failures.isEmpty()) {
            return new Verdict("HIT", String.join("；", failures) + (complete ? "" : "。覆盖缺口：" + gap));
        }
        return complete ? new Verdict("PASS", success) : new Verdict("NOT_COVERED", gap);
    }
}
