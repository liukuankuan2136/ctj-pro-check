package com.procheck.cloud;

import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import static org.junit.jupiter.api.Assertions.*;

class InterfaceContractLoaderTest {
    @TempDir Path root;

    @Test
    void loadsMultipleContractFilesAndProducts() throws Exception {
        write("contracts/a.yml", contract("api.one", "1", "src/One.java", "One", ""));
        write("contracts/nested/b.yml", contract("api.two", "2", "src/Two.java", "Two",
                "product: {id: prod-b, name: 产品乙}"));

        var result = load();

        assertTrue(result.valid(), () -> String.join("；", result.errors()));
        assertEquals(Set.of("mr-code-change.api.one@1", "mr-code-change.api.two@2"),
                result.snapshot().detectors().keySet());
        var one = info(result, "api.one");
        assertEquals("默认产品", one.productId());
        assertEquals("默认产品", one.productName());
        var two = info(result, "api.two");
        assertEquals("prod-b", two.productId());
        assertEquals("产品乙", two.productName());
    }

    @Test
    void allowsDifferentVersionsOfSameInterface() throws Exception {
        write("contracts/a.yml", contract("api.one", "1", "src/One.java", "One", ""));
        write("contracts/b.yml", contract("api.one", "2", "src/One.java", "One", ""));

        var result = load();

        assertTrue(result.valid(), () -> String.join("；", result.errors()));
        assertEquals(Set.of("mr-code-change.api.one@1", "mr-code-change.api.one@2"),
                result.snapshot().detectors().keySet());
    }

    @Test
    void rejectsDuplicateInterfaceVersion() throws Exception {
        write("contracts/a.yml", contract("api.one", "1", "src/One.java", "One", ""));
        write("contracts/b.yml", contract("api.one", "1", "src/One.java", "One", ""));

        var result = load();

        assertFalse(result.valid());
        assertTrue(result.errors().stream().anyMatch(error -> error.contains("重复")), result.errors()::toString);
    }

    @Test
    void skipsInterfaceWithoutEnabledTrigger() throws Exception {
        write("contracts/a.yml", contract("api.one", "1", "src/One.java", "One", "")
                .replace("enabled: true", "enabled: false"));

        var result = load();

        assertTrue(result.valid(), () -> String.join("；", result.errors()));
        assertTrue(result.snapshot().detectors().isEmpty());
        assertTrue(result.warnings().stream().anyMatch(warning -> warning.contains("没有启用")), result.warnings()::toString);
    }

    @Test
    void warnsAboutDetectorWithoutCatalogAndCatalogWithoutDetector() throws Exception {
        write("contracts/a.yml", contract("api.one", "1", "src/One.java", "One", ""));
        write("rules/a.json", catalog("R-1", "mr-code-change.missing", "1"));

        var result = load();

        assertTrue(result.valid(), () -> String.join("；", result.errors()));
        assertTrue(result.warnings().stream().anyMatch(warning -> warning.contains("没有匹配条目")), result.warnings()::toString);
        assertTrue(result.warnings().stream().anyMatch(warning -> warning.contains("没有对应接口契约")), result.warnings()::toString);
    }

    @Test
    void linksCatalogRulesToInterface() throws Exception {
        write("contracts/a.yml", contract("api.one", "1", "src/One.java", "One", ""));
        write("rules/a.json", catalog("R-1", "mr-code-change.api.one", "1"));

        var result = load();

        assertTrue(result.valid(), () -> String.join("；", result.errors()));
        assertEquals(java.util.List.of("R-1@1"), info(result, "api.one").catalogRules());
        assertTrue(result.warnings().isEmpty(), result.warnings()::toString);
    }

    @Test
    void rejectsOversizedFile() throws Exception {
        write("contracts/a.yml", contract("api.one", "1", "src/One.java", "One", "")
                + "\n# " + "x".repeat(200));

        var result = new InterfaceContractLoader(new InterfaceContractLoader.Limits(120, 10, 10))
                .loadExternal(root, new InterfaceContractLoader.Limits(120, 10, 10), Set.of(), Set.of());

        assertFalse(result.valid());
        assertTrue(result.errors().stream().anyMatch(error -> error.contains("大小上限")), result.errors()::toString);
    }

    @Test
    void rejectsDuplicateYamlKeys() throws Exception {
        write("contracts/a.yml", "formatVersion: 1\nformatVersion: 2\n");

        var result = load();

        assertFalse(result.valid());
        assertTrue(result.errors().stream().anyMatch(error -> error.contains("YAML")), result.errors()::toString);
    }

    @Test
    void rejectsUnsafeYamlTag() throws Exception {
        write("contracts/a.yml", "formatVersion: 1\ninterfaces: !custom []\n");

        var result = load();

        assertFalse(result.valid());
    }

    @Test
    void inspectsLocalScriptWatch() throws Exception {
        write("contracts/a.yml", contractWithScript("db/7.sql"));
        Path script = root.resolve("scripts/db/7.sql");
        Files.createDirectories(script.getParent());
        Files.writeString(script, """
                INSERT INTO E_VOUCHER_UNIFORM_FIELDS (ID, VOU_TYPE, TABLE_TYPE, FIELD_NAME, UNIFORM_FIELD_NAME)
                VALUES ('1', '1801', '1', 'total', 'total');
                """, StandardCharsets.UTF_8);

        var result = new InterfaceContractLoader(InterfaceContractLoader.Limits.defaults())
                .loadExternal(root, root.resolve("scripts"), InterfaceContractLoader.Limits.defaults(),
                        Set.of(), Set.of());

        assertTrue(result.valid(), () -> String.join("；", result.errors()));
        assertEquals(1, result.snapshot().scripts().size());
        var scriptInfo = result.snapshot().scripts().get(0);
        assertEquals("OK", scriptInfo.status());
        assertNotNull(scriptInfo.sha256());
        assertEquals("db/7.sql", scriptInfo.file());
        assertEquals("E_VOUCHER_UNIFORM_FIELDS", scriptInfo.affects().get(0).get("table"));
        assertEquals(java.util.List.of("VOU_TYPE", "TABLE_TYPE", "UNIFORM_FIELD_NAME"),
                scriptInfo.affects().get(0).get("keyColumns"));
        assertEquals(1, scriptInfo.rows().get("E_VOUCHER_UNIFORM_FIELDS").size());
        assertEquals("total", scriptInfo.rows().get("E_VOUCHER_UNIFORM_FIELDS").get(0).get("UNIFORM_FIELD_NAME"));
    }

    @Test
    void parsesRelatedSymbolsWithoutRejectingMissingFiles() throws Exception {
        write("contracts/a.yml", """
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
                    relatedSymbols:
                      - file: src/Vo.java
                        symbol: Vo
                        relation: RESPONSE_MODEL
                """);

        var result = load();

        assertTrue(result.valid(), () -> String.join("；", result.errors()));
        var detector = result.snapshot().detectors().get("mr-code-change.api.one@1");
        assertNotNull(detector);
    }

    @Test
    void rejectsUnknownRelatedRelation() throws Exception {
        write("contracts/a.yml", """
                formatVersion: 1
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
                    relatedSymbols:
                      - file: src/Vo.java
                        symbol: Vo
                        relation: BOGUS
                """);

        var result = load();

        assertFalse(result.valid());
        assertTrue(result.errors().stream().anyMatch(error -> error.contains("relation")), result.errors()::toString);
    }

    @Test
    void reportsMissingScriptWithoutRejectingContract() throws Exception {
        write("contracts/a.yml", contractWithScript("db/missing.sql"));

        var result = new InterfaceContractLoader(InterfaceContractLoader.Limits.defaults())
                .loadExternal(root, root.resolve("scripts"), InterfaceContractLoader.Limits.defaults(),
                        Set.of(), Set.of());

        assertTrue(result.valid(), () -> String.join("；", result.errors()));
        assertEquals("MISSING", result.snapshot().scripts().get(0).status());
        assertTrue(result.warnings().stream().anyMatch(warning -> warning.contains("脚本监控")), result.warnings()::toString);
    }

    @Test
    void marksScriptNotConfiguredWhenDirectoryIsAbsent() throws Exception {
        write("contracts/a.yml", contractWithScript("db/7.sql"));

        var result = load();

        assertTrue(result.valid(), () -> String.join("；", result.errors()));
        assertEquals("NOT_CONFIGURED", result.snapshot().scripts().get(0).status());
    }

    @Test
    void loadsClasspathFallback() {
        var result = new InterfaceContractLoader(InterfaceContractLoader.Limits.defaults()).loadClasspathFallback();

        assertTrue(result.valid(), () -> String.join("；", result.errors()));
        assertTrue(result.snapshot().detectors().containsKey("mr-code-change.evasp.voucher.download-by-id@1"));
        assertTrue(result.snapshot().detectors().containsKey("mr-code-change.evasp.voucher.download-by-id@2"));
        assertTrue(result.snapshot().detectors().containsKey("mr-code-change.evasp.voucher.download-by-id@3"));
        assertTrue(result.snapshot().detectors().containsKey("mr-code-change.evasp.voucher.download-by-id@4"));
        assertTrue(result.snapshot().catalog().containsKey("API-01.voucher-download-change@4"));
        assertTrue(result.snapshot().catalog().containsKey("API-01.voucher-download-change@1"));
        assertTrue(result.warnings().isEmpty(), result.warnings()::toString);
    }

    private InterfaceContractLoader.Result load() {
        return new InterfaceContractLoader(InterfaceContractLoader.Limits.defaults())
                .loadExternal(root, InterfaceContractLoader.Limits.defaults(), Set.of(), Set.of());
    }

    private static InterfaceSnapshot.InterfaceInfo info(InterfaceContractLoader.Result result, String id) {
        return result.snapshot().interfaces().stream().filter(info -> id.equals(info.interfaceId()))
                .findFirst().orElseThrow();
    }

    private void write(String path, String content) throws Exception {
        Path file = root.resolve(path);
        Files.createDirectories(file.getParent());
        Files.writeString(file, content, StandardCharsets.UTF_8);
    }

    private static String contract(String id, String version, String file, String symbol, String extra) {
        return """
                formatVersion: 1
                source:
                  product: 默认产品
                interfaces:
                  - id: %s
                    version: %s
                    title: 接口%s
                    %s
                    endpoint: {method: GET, path: /%s}
                    alertTriggers:
                      - {id: T1, type: mr-code-change, enabled: true, scope: codeWatch}
                    codeWatch:
                      - file: %s
                        symbol: %s
                        observation: 监控点
                """.formatted(id, version, id, extra, id, file, symbol);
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
                            voucherTypes: ['1801', '3000']
                """.formatted(scriptFile);
    }

    private static String catalog(String ruleId, String detectorId, String detectorVersion) {
        return """
                {"rules":[{"ruleId":"%s","ruleVersion":"1","title":"t","category":"PRODUCT",
                "source":"INTERFACE_IMPACT","detectorId":"%s","detectorVersion":"%s",
                "severity":"INFO","parameters":{}}]}
                """.formatted(ruleId, detectorId, detectorVersion);
    }
}
