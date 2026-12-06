package com.procheck.cloud;

import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Properties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;

/** 单个配置文件指定模型；不做模型网关，也不在代码里写死供应商。 */
@Component
final class AiConfig {
    static final String PROMPT_VERSION = "v1";
    private static final Logger log = LoggerFactory.getLogger(AiConfig.class);

    private final boolean enabled;
    private final String baseUrl;
    private final String model;
    private final String apiKey;
    private final int timeoutMs;
    private final int maxTokens;
    private final boolean enableThinking;

    AiConfig(Environment env) {
        String path = firstNonBlank(env.getProperty("PROCHECK_AI_CONFIG"), env.getProperty("procheck.ai.config"));
        var properties = new Properties();
        if (!path.isBlank()) {
            try (var stream = Files.newInputStream(Path.of(path));
                 var reader = new InputStreamReader(stream, StandardCharsets.UTF_8)) {
                properties.load(reader);
            } catch (IOException e) {
                log.error("AI 配置文件读取失败，AI 解读未启用：{}", e.getMessage());
            }
        }
        String base = strip(properties.getProperty("base-url", ""));
        String configuredModel = strip(properties.getProperty("model", ""));
        boolean configured = Boolean.parseBoolean(strip(properties.getProperty("enabled", "false")));
        if (configured && (base.isBlank() || configuredModel.isBlank())) {
            log.error("AI 配置缺少 base-url 或 model，AI 解读未启用");
            configured = false;
        }
        this.enabled = configured;
        this.baseUrl = base.endsWith("/") ? base.substring(0, base.length() - 1) : base;
        this.model = configuredModel;
        this.apiKey = strip(properties.getProperty("api-key", ""));
        this.timeoutMs = integer(properties, "timeout-ms", 30000);
        this.maxTokens = integer(properties, "max-tokens", 1200);
        this.enableThinking = Boolean.parseBoolean(strip(properties.getProperty("enable-thinking", "false")));
        if (enabled) {
            log.info("AI 解读已启用：model={}, baseUrl={}, promptVersion={}", model, baseUrl, PROMPT_VERSION);
        } else {
            log.info("AI 解读未启用");
        }
    }

    boolean enabled() { return enabled; }
    String baseUrl() { return baseUrl; }
    String endpoint() { return baseUrl + "/chat/completions"; }
    String model() { return model; }
    String apiKey() { return apiKey; }
    int timeoutMs() { return timeoutMs; }
    int maxTokens() { return maxTokens; }
    boolean enableThinking() { return enableThinking; }

    private static int integer(Properties properties, String key, int fallback) {
        try {
            String value = properties.getProperty(key);
            return value == null || value.isBlank() ? fallback : Integer.parseInt(value.strip());
        } catch (NumberFormatException e) {
            return fallback;
        }
    }

    private static String firstNonBlank(String... values) {
        for (String value : values) if (value != null && !value.isBlank()) return value.strip();
        return "";
    }

    private static String strip(String value) {
        return value == null ? "" : value.strip();
    }
}
