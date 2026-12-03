package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;
import java.nio.charset.Charset;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.objects;

/** 以生效的编辑器设置和未通过 Git 转换的保存样本核对文件格式。 */
final class EditorFormatEvidence {
    private EditorFormatEvidence() {}

    static Verdict assess(Map<String, Object> material) {
        text(material, "scopeRef");
        text(material, "policyRef");
        if (!flag(material, "liveSettingsObserved")) {
            return new Verdict("NOT_COVERED", "版本库存储和声明配置无法证明目标编辑器的生效设置");
        }
        text(material, "editorVersion");
        text(material, "effectiveSettingsRef");
        String configuration = text(material, "configurationSource");
        if ("EDITORCONFIG".equals(configuration)) {
            text(material, "editorConfigRef");
        } else if (!"IDE".equals(configuration)) {
            throw Problem.bad("无法识别编辑器编码配置来源");
        }
        var failures = new ArrayList<String>();
        String encoding = text(material, "effectiveEncoding");
        try {
            if (!Charset.forName(encoding).equals(StandardCharsets.UTF_8)) {
                failures.add("编辑器实际编码为 " + encoding);
            }
        } catch (IllegalArgumentException unsupported) {
            throw Problem.bad("无法识别编辑器实际编码名称");
        }
        if (!"LF".equals(lineEnding(material, "effectiveLineEnding"))) {
            failures.add("编辑器换行符为 " + material.get("effectiveLineEnding"));
        }
        var samples = new HashSet<String>();
        for (var row : objects(material.get("savedSamples"))) {
            String path = text(row, "path");
            if (!Rules.relativePath(path) || !samples.add(path)) {
                throw Problem.bad("保存样本需要唯一的仓库相对文件路径");
            }
            text(row, "savedBytesRef");
            if (!flag(row, "utf8Valid") || !Set.of("LF", "NONE").contains(lineEnding(row, "observedLineEnding"))) {
                failures.add("编辑器保存样本 " + path + " 未满足 UTF-8 或 LF");
            }
        }
        if (!failures.isEmpty()) {
            return new Verdict("HIT", String.join("。", failures.stream().limit(5).toList()));
        }
        if (samples.isEmpty() || !flag(material, "representativeFilesVerified")) {
            return new Verdict("NOT_COVERED", "缺少未经过 Git 规范化的代表性文件保存样本");
        }
        return new Verdict("PASS", "生效编辑器设置及代表文件保存样本均使用 UTF-8 和 LF");
    }

    private static String lineEnding(Map<String, Object> material, String field) {
        String ending = text(material, field);
        if (!Set.of("LF", "CRLF", "CR", "MIXED", "NONE").contains(ending)) {
            throw Problem.bad("无法识别已观测的换行类型");
        }
        return ending;
    }
}
