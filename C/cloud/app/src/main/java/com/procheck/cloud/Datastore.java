package com.procheck.cloud;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import java.util.*;
import java.util.function.Supplier;

@Component
final class Datastore {
    private final JdbcTemplate jdbc;
    private final ObjectMapper json;
    private final TransactionTemplate transactions;

    Datastore(JdbcTemplate jdbc, ObjectMapper json, PlatformTransactionManager transactionManager) {
        this.jdbc = jdbc;
        this.json = json;
        transactions = new TransactionTemplate(transactionManager);
    }

    // One application writer. The lock covers commit as well as all version checks.
    synchronized <T> T atomic(Supplier<T> work) { return transactions.execute(status -> work.get()); }

    int update(String sql, Object... args) { return jdbc.update(sql, args); }

    String scalar(String sql, Object... args) {
        var rows = jdbc.query(sql, (rs, index) -> rs.getString(1), args);
        return rows.isEmpty() ? null : rows.get(0);
    }

    Map<String, Object> one(String sql, Object... args) {
        String value = scalar(sql, args);
        return value == null ? null : parse(value);
    }

    List<Map<String, Object>> many(String sql, Object... args) {
        return jdbc.query(sql, (rs, index) -> parse(rs.getString(1)), args);
    }

    Map<String, Object> parse(String value) {
        try { return json.readValue(value, new TypeReference<>() {}); }
        catch (Exception e) { throw new IllegalStateException("无法解析 JSON", e); }
    }

    String encode(Object data) {
        try { return json.writeValueAsString(data); }
        catch (Exception e) { throw new IllegalStateException("无法序列化 JSON", e); }
    }
}
