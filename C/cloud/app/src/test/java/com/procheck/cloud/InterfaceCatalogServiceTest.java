package com.procheck.cloud;

import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.List;
import java.util.Map;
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

    @Test
    void reportsLocalScriptFieldChanges() throws Exception {
        var rules = mock(Rules.class);
        when(rules.staticDetectorKeys()).thenReturn(Set.of());
        when(rules.builtInCatalogDetectorKeys()).thenReturn(Set.of());
        write("contracts/a.yml", contractWithScript("db/7.sql"));
        write("rules/a.json", catalog());
        write("scripts/db/7.sql", """
                INSERT INTO E_VOUCHER_UNIFORM_FIELDS (ID, VOU_TYPE, TABLE_TYPE, FIELD_NAME, UNIFORM_FIELD_NAME)
                VALUES ('1', '1801', '1', 'total', 'total');
                INSERT INTO E_VOUCHER_UNIFORM_FIELDS (ID, VOU_TYPE, TABLE_TYPE, FIELD_NAME, UNIFORM_FIELD_NAME)
                VALUES ('2', '1801', '1', 'buyer', 'buyer');
                """);

        var service = new InterfaceCatalogService(rules, environment());
        service.reloadNow();

        assertEquals("OK", script(service).get("status"));
        Object firstHash = script(service).get("sha256");
        assertNotNull(firstHash);
        assertTrue(((List<?>) service.status().get("scriptChanges")).isEmpty());

        write("scripts/db/7.sql", """
                INSERT INTO E_VOUCHER_UNIFORM_FIELDS (ID, VOU_TYPE, TABLE_TYPE, FIELD_NAME, UNIFORM_FIELD_NAME)
                VALUES ('1', '1801', '1', 'total', 'total');
                INSERT INTO E_VOUCHER_UNIFORM_FIELDS (ID, VOU_TYPE, TABLE_TYPE, FIELD_NAME, UNIFORM_FIELD_NAME)
                VALUES ('2', '1801', '1', 'buyerName', 'buyer');
                INSERT INTO E_VOUCHER_UNIFORM_FIELDS (ID, VOU_TYPE, TABLE_TYPE, FIELD_NAME, UNIFORM_FIELD_NAME)
                VALUES ('3', '1801', '1', 'seller', 'seller');
                """);
        service.reloadNow();

        assertEquals("OK", script(service).get("status"));
        assertNotEquals(firstHash, script(service).get("sha256"));
        var changes = (List<?>) service.status().get("scriptChanges");
        assertFalse(changes.isEmpty());
        var changed = changes.stream().filter(change -> operation(change, "CHANGED")).findFirst().orElseThrow();
        assertEquals("buyer", ((Map<?, ?>) ((Map<?, ?>) changed).get("key")).get("UNIFORM_FIELD_NAME"));
        assertEquals("buyer", ((Map<?, ?>) ((Map<?, ?>) changed).get("before")).get("FIELD_NAME"));
        assertEquals("buyerName", ((Map<?, ?>) ((Map<?, ?>) changed).get("after")).get("FIELD_NAME"));
        var added = changes.stream().filter(change -> operation(change, "ADDED")).findFirst().orElseThrow();
        assertEquals("seller", ((Map<?, ?>) ((Map<?, ?>) added).get("key")).get("UNIFORM_FIELD_NAME"));
    }

    private MockEnvironment environment() {
        var env = new MockEnvironment();
        env.setProperty("procheck.interface.dir", root.toString());
        env.setProperty("procheck.script.dir", root.resolve("scripts").toString());
        return env;
    }

    private static boolean operation(Object change, String expected) {
        return change instanceof Map<?, ?> map && expected.equals(map.get("operation"));
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> script(InterfaceCatalogService service) {
        var scripts = (List<?>) service.status().get("scripts");
        return (Map<String, Object>) scripts.get(0);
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

    private static String contractWithScript(String scriptFile) {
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
                        observation: 监控点
                    scriptWatch:
                      - id: MAPPING
                        source: LOCAL_DIRECTORY
                        file: %s
                        observation: 映射脚本
                        affects:
                          - table: E_VOUCHER_UNIFORM_FIELDS
                            keyColumns: [VOU_TYPE, TABLE_TYPE, UNIFORM_FIELD_NAME]
                            responseLocation: data.jsonData
                """.formatted(scriptFile);
    }

    private static String catalog() {
        return """
                {"rules":[{"ruleId":"R-1","ruleVersion":"1","title":"t","category":"PRODUCT",
                "source":"INTERFACE_IMPACT","detectorId":"mr-code-change.api.one","detectorVersion":"1",
                "severity":"INFO","parameters":{}}]}
                """;
    }
}
