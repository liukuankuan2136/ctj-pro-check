package example;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.time.OffsetDateTime;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.apache.ibatis.builder.xml.XMLMapperBuilder;
import org.apache.ibatis.datasource.unpooled.UnpooledDataSource;
import org.apache.ibatis.executor.statement.StatementHandler;
import org.apache.ibatis.io.Resources;
import org.apache.ibatis.mapping.Environment;
import org.apache.ibatis.plugin.Interceptor;
import org.apache.ibatis.plugin.Intercepts;
import org.apache.ibatis.plugin.Invocation;
import org.apache.ibatis.plugin.Signature;
import org.apache.ibatis.session.Configuration;
import org.apache.ibatis.session.SqlSessionFactory;
import org.apache.ibatis.session.SqlSessionFactoryBuilder;
import org.apache.ibatis.transaction.jdbc.JdbcTransactionFactory;

/** 在三个受控事务顺序中记录 MyBatis 准备的 SQL 和提交后的独立读回。 */
class OrmUpdateProbe {
    private static final String URL = "jdbc:h2:mem:contacts;DB_CLOSE_DELAY=-1";
    private static final OffsetDateTime NOW = OffsetDateTime.parse("2040-01-02T03:04:05Z");

    @Intercepts(@Signature(type = StatementHandler.class, method = "prepare", args = {Connection.class, Integer.class}))
    public static class SqlTrace implements Interceptor {
        String sql;

        @Override public Object intercept(Invocation invocation) throws Throwable {
            if (sql != null) {
                throw new IllegalStateException("预期每次只执行一个业务更新");
            }
            sql = ((StatementHandler) invocation.getTarget()).getBoundSql().getSql();
            return invocation.proceed();
        }
    }

    public static void main(String[] arguments) throws Exception {
        var source = new UnpooledDataSource("org.h2.Driver", URL, "sa", "");
        var configuration = new Configuration(new Environment("controlled", new JdbcTransactionFactory(), source));
        var trace = new SqlTrace();
        configuration.addInterceptor(trace);
        try (var mapper = Resources.getResourceAsStream("ContactMapper.xml")) {
            new XMLMapperBuilder(mapper, configuration, "ContactMapper.xml", configuration.getSqlFragments()).parse();
        }
        var sessionFactory = new SqlSessionFactoryBuilder().build(configuration);
        try (var connection = connect(); var statement = connection.createStatement()) {
            statement.execute("CREATE TABLE contacts (id INTEGER PRIMARY KEY, phone VARCHAR(24), name VARCHAR(24), "
                    + "update_time TIMESTAMP WITH TIME ZONE)");
            System.out.println(connection.getMetaData().getDatabaseProductVersion());
        }
        System.out.println(Configuration.class.getPackage().getImplementationVersion());
        System.out.println(NOW.toInstant());
        for (String scenario : List.of("CHANGE", "CLEAR", "CONCURRENT")) {
            measure(sessionFactory, trace, scenario);
        }
    }

    private static Connection connect() throws SQLException {
        return DriverManager.getConnection(URL, "sa", "");
    }

    private static void measure(SqlSessionFactory factory, SqlTrace trace, String scenario) throws SQLException {
        try (var connection = connect(); var statement = connection.createStatement()) {
            statement.executeUpdate("DELETE FROM contacts");
            statement.executeUpdate("INSERT INTO contacts VALUES (1, 'original', 'before', TIMESTAMP WITH TIME ZONE '2020-01-01 00:00:00Z')");
        }
        String[] before = read();
        String concurrent = "<null>";
        if (scenario.equals("CONCURRENT")) {
            // 应用已读旧值，另一连接先改姓名并提交，随后才执行原应用的部分更新。
            try (var connection = connect(); var statement = connection.createStatement()) {
                statement.executeUpdate("UPDATE contacts SET name = 'newer' WHERE id = 1");
            }
            concurrent = read()[1];
        }
        String phone = scenario.equals("CLEAR") ? null : "changed";
        Map<String, Object> values = new LinkedHashMap<>();
        values.put("id", 1);
        values.put("phone", phone);
        values.put("staleName", before[1]);
        values.put("now", NOW);
        trace.sql = null;
        int rows;
        try (var session = factory.openSession()) {
            rows = session.update("example.ContactMapper.patchPhone", values);
            session.commit();
        }
        String actualSql = trace.sql.strip().replaceAll("\\s+", " ");
        String set = actualSql.substring(actualSql.indexOf(" SET ") + 5, actualSql.indexOf(" WHERE "));
        String[] columns = Arrays.stream(set.split(",")).map(field -> field.split("=")[0].strip()).toArray(String[]::new);
        String[] after = read();
        System.out.println(String.join("|", scenario, Integer.toString(rows), phone == null ? "<null>" : phone, concurrent,
                String.join(",", columns), String.join("|", before), String.join("|", after), actualSql));
    }

    private static String[] read() throws SQLException {
        try (var connection = connect(); var statement = connection.createStatement();
             var result = statement.executeQuery("SELECT phone, name, update_time FROM contacts WHERE id = 1")) {
            if (!result.next()) {
                throw new IllegalStateException("预期能读回测试行");
            }
            String phone = result.getString("phone");
            return new String[] {phone == null ? "<null>" : phone, result.getString("name"),
                    result.getObject("update_time", OffsetDateTime.class).toInstant().toString()};
        }
    }
}
