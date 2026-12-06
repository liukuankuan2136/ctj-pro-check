package com.procheck.cloud;

import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.mockito.ArgumentCaptor;
import org.springframework.mock.env.MockEnvironment;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

class InterfaceCatalogServiceTest {
    @TempDir Path root;

    @Test
    void installsExternalSnapshotAndRejectsSameVersionChange() throws Exception {
        var rules = mock(Rules.class);
        when(rules.staticDetectorKeys()).thenReturn(Set.of());
        when(rules.builtInCatalogDetectorKeys()).thenReturn(Set.of());
        write("contracts/a.yml", contract("观察点一"));
        write("rules/a.json", catalog());

        var service = new InterfaceCatalogService(rules, environment());
        service.reloadNow();

        var installed = ArgumentCaptor.forClass(InterfaceSnapshot.class);
        verify(rules).installInterfaceSnapshot(installed.capture());
        assertTrue(installed.getValue().detectors().containsKey("mr-code-change.api.one@1"));
        assertEquals(true, service.status().get("lastAttemptOk"));
        assertEquals("EXTERNAL", service.status().get("source"));

        write("contracts/a.yml", contract("观察点二，内容变长"));
        service.reloadNow();

        verify(rules, times(1)).installInterfaceSnapshot(any());
        assertEquals(false, service.status().get("lastAttemptOk"));
        assertTrue(errors(service).stream().anyMatch(error -> error.contains("同一版本")), errors(service)::toString);
    }

    @Test
    void invalidReloadKeepsLastKnownGood() throws Exception {
        var rules = mock(Rules.class);
        when(rules.staticDetectorKeys()).thenReturn(Set.of());
        when(rules.builtInCatalogDetectorKeys()).thenReturn(Set.of());
        write("contracts/a.yml", contract("观察点一"));
        write("rules/a.json", catalog());

        var service = new InterfaceCatalogService(rules, environment());
        service.reloadNow();
        write("contracts/a.yml", "formatVersion: 1\ninterfaces: [\n");

        service.reloadNow();

        verify(rules, times(1)).installInterfaceSnapshot(any());
        assertEquals(false, service.status().get("lastAttemptOk"));
        assertFalse(errors(service).isEmpty());
        assertNotNull(service.status().get("loadedAt"));
    }

    @Test
    void loadsClasspathFallbackWhenDirectoryIsBlank() {
        var rules = mock(Rules.class);
        var service = new InterfaceCatalogService(rules, new MockEnvironment());

        service.reloadNow();

        var installed = ArgumentCaptor.forClass(InterfaceSnapshot.class);
        verify(rules).installInterfaceSnapshot(installed.capture());
        assertTrue(installed.getValue().detectors().containsKey("mr-code-change.evasp.voucher.download-by-id@1"));
        assertEquals("CLASSPATH", service.status().get("source"));
    }

    private MockEnvironment environment() {
        var env = new MockEnvironment();
        env.setProperty("procheck.interface.dir", root.toString());
        return env;
    }

    private static List<String> errors(InterfaceCatalogService service) {
        return ((List<?>) service.status().get("errors")).stream().map(Object::toString).toList();
    }

    private void write(String path, String content) throws Exception {
        Path file = root.resolve(path);
        Files.createDirectories(file.getParent());
        Files.writeString(file, content, StandardCharsets.UTF_8);
    }

    private static String contract(String observation) {
        return """
                formatVersion: 1
                source:
                  product: 默认产品
                interfaces:
                  - id: api.one
                    version: 1
                    title: 接口一
                    endpoint: {method: GET, path: /x}
                    alertTriggers:
                      - {id: T1, type: mr-code-change, enabled: true, scope: codeWatch}
                    codeWatch:
                      - file: src/One.java
                        symbol: One
                        observation: %s
                """.formatted(observation);
    }

    private static String catalog() {
        return """
                {"rules":[{"ruleId":"R-1","ruleVersion":"1","title":"t","category":"PRODUCT",
                "source":"INTERFACE_IMPACT","detectorId":"mr-code-change.api.one","detectorVersion":"1",
                "severity":"INFO","parameters":{}}]}
                """;
    }
}
