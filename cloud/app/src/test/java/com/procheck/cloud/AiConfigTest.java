package com.procheck.cloud;

import java.nio.file.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.mock.env.MockEnvironment;
import static org.junit.jupiter.api.Assertions.*;

class AiConfigTest {
    @TempDir Path root;

    @Test
    void loadsConfigFile() throws Exception {
        Path file = root.resolve("ai.properties");
        Files.writeString(file, """
                enabled=true
                base-url=http://127.0.0.1:8000/v1/
                model=test-model
                api-key=1
                timeout-ms=1500
                max-tokens=300
                enable-thinking=false
                """);
        var env = new MockEnvironment().withProperty("PROCHECK_AI_CONFIG", file.toString());

        var config = new AiConfig(env);

        assertTrue(config.enabled());
        assertEquals("http://127.0.0.1:8000/v1/chat/completions", config.endpoint());
        assertEquals("test-model", config.model());
        assertEquals(1500, config.timeoutMs());
        assertEquals(300, config.maxTokens());
        assertFalse(config.enableThinking());
    }

    @Test
    void disabledWithoutConfigPath() {
        assertFalse(new AiConfig(new MockEnvironment()).enabled());
    }

    @Test
    void disabledWhenRequiredFieldsMissing() throws Exception {
        Path file = root.resolve("ai.properties");
        Files.writeString(file, "enabled=true\n");
        var env = new MockEnvironment().withProperty("PROCHECK_AI_CONFIG", file.toString());

        assertFalse(new AiConfig(env).enabled());
    }
}
