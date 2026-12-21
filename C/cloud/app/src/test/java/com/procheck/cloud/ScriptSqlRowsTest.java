package com.procheck.cloud;

import java.util.Set;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class ScriptSqlRowsTest {
    @Test
    void parsesMultilineInsertAndQuotedComma() {
        var rows = ScriptSqlRows.parse("""
                -- 初始化映射
                INSERT INTO E_VOUCHER_UNIFORM_FIELDS
                  (ID, VOU_TYPE, TABLE_TYPE, FIELD_NAME, UNIFORM_FIELD_NAME)
                VALUES
                  ('1', '1801', '1', 'buyer', 'buyer,with,comma');
                """, Set.of("E_VOUCHER_UNIFORM_FIELDS"));

        var table = rows.get("E_VOUCHER_UNIFORM_FIELDS");
        assertEquals(1, table.size());
        assertEquals("1801", table.get(0).get("VOU_TYPE"));
        assertEquals("buyer,with,comma", table.get(0).get("UNIFORM_FIELD_NAME"));
    }

    @Test
    void ignoresUnknownTablesAndMalformedRows() {
        var rows = ScriptSqlRows.parse("""
                INSERT INTO OTHER_TABLE (ID) VALUES ('1');
                INSERT INTO E_VOUCHER_UNIFORM_FIELDS (ID, VOU_TYPE) VALUES ('1');
                """, Set.of("E_VOUCHER_UNIFORM_FIELDS"));

        assertTrue(rows.getOrDefault("E_VOUCHER_UNIFORM_FIELDS", java.util.List.of()).isEmpty());
        assertFalse(rows.containsKey("OTHER_TABLE"));
    }
}
