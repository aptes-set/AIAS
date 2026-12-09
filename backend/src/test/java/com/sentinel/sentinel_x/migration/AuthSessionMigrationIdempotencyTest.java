package com.sentinel.sentinel_x.migration;

import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.Test;

import java.io.InputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.List;
import java.util.Properties;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Stream;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * P7-01（L1）：V29 迁移可重复。
 *
 * <p>做法：随机 schema + Flyway 全量迁移，然后把 {@code V29__auth_session.sql}
 * 的语句**再手工执行两遍**，断言不抛异常、表与索引都只有一份。这正是
 * "迁移可重复执行"的机器证据（不是看文件里有没有写 IF NOT EXISTS）。</p>
 */
class AuthSessionMigrationIdempotencyTest {

    private static final Pattern JDBC_URL = Pattern.compile("^jdbc:mysql://([^/]+)/([^?]*)\\??(.*)$");
    private static final String MIGRATION = "db/migration/V29__auth_session.sql";

    private final DbTarget target = DbTarget.fromClasspathProperties();

    @Test
    void v29CanBeAppliedRepeatedlyWithoutErrorOrDuplicates() throws Exception {
        String schema = "aias_p7_mig_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        try {
            createSchema(schema);
            Flyway flyway = Flyway.configure()
                    .dataSource(target.schemaUrl(schema), target.user, target.password)
                    .locations("classpath:db/migration")
                    .cleanDisabled(true)
                    .load();
            assertTrue(flyway.migrate().success, "全量迁移必须成功");

            assertTrue(tableExists(schema, "auth_session"), "V29 必须建出 auth_session");
            assertEquals("task_id,label", indexColumns(schema, "auth_session", "uk_auth_session_task_label"),
                    "唯一约束必须是 (task_id, label)");

            List<String> statements = migrationStatements();
            assertTrue(statements.size() >= 2, "V29 语句数异常: " + statements.size());

            // 第一次手工重放：Flyway 已跑过一次，这里再跑两次，共 3 次执行
            for (int round = 0; round < 2; round++) {
                executeAll(schema, statements);
            }

            assertEquals(1, indexNameCount(schema, "auth_session", "idx_auth_session_task_expires"),
                    "重复执行不能建出第二份 idx_auth_session_task_expires");
            assertEquals("task_id,expires_at",
                    indexColumns(schema, "auth_session", "idx_auth_session_task_expires"),
                    "索引必须是 (task_id, expires_at)");
            assertEquals(1, indexNameCount(schema, "auth_session", "uk_auth_session_task_label"),
                    "重复执行不能建出第二份唯一键");
        } finally {
            dropSchema(schema);
        }
    }

    // ------------------------------------------------------------------ helpers

    private List<String> migrationStatements() throws Exception {
        URL url = getClass().getClassLoader().getResource(MIGRATION);
        assertNotNull(url, "classpath 里找不到 " + MIGRATION);
        Path path = Paths.get(url.toURI());
        List<String> lines = Files.readAllLines(path, StandardCharsets.UTF_8);
        StringBuilder sql = new StringBuilder();
        for (String line : lines) {
            if (line.trim().startsWith("--")) {
                continue;  // 注释整行丢掉，避免被当成语句发给 MySQL
            }
            sql.append(line).append('\n');
        }
        List<String> statements = new ArrayList<>();
        for (String part : sql.toString().split(";")) {
            if (!part.isBlank()) {
                statements.add(part.trim());
            }
        }
        return statements;
    }

    private void executeAll(String schema, List<String> statements) throws Exception {
        try (Connection connection = DriverManager.getConnection(
                target.schemaUrl(schema), target.user, target.password);
             Statement statement = connection.createStatement()) {
            for (String sql : statements) {
                statement.execute(sql);
            }
        }
    }

    private void createSchema(String schema) throws Exception {
        try (Connection connection = DriverManager.getConnection(
                target.serverUrl(), target.user, target.password);
             Statement statement = connection.createStatement()) {
            statement.execute("CREATE SCHEMA `" + schema + "` DEFAULT CHARACTER SET utf8mb4 "
                    + "COLLATE utf8mb4_unicode_ci");
        }
    }

    private void dropSchema(String schema) {
        try (Connection connection = DriverManager.getConnection(
                target.serverUrl(), target.user, target.password);
             Statement statement = connection.createStatement()) {
            statement.execute("DROP SCHEMA IF EXISTS `" + schema + "`");
        } catch (Exception ignored) {
            // 清理失败不能掩盖断言错误
        }
    }

    private boolean tableExists(String schema, String table) throws Exception {
        return countQuery("SELECT COUNT(*) FROM information_schema.TABLES "
                + "WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?", schema, table) > 0;
    }

    private String indexColumns(String schema, String table, String indexName) throws Exception {
        try (Connection connection = DriverManager.getConnection(
                target.schemaUrl(schema), target.user, target.password);
             PreparedStatement statement = connection.prepareStatement(
                     "SELECT GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) FROM information_schema.STATISTICS "
                             + "WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ? AND INDEX_NAME = ?")) {
            statement.setString(1, schema);
            statement.setString(2, table);
            statement.setString(3, indexName);
            try (ResultSet resultSet = statement.executeQuery()) {
                return resultSet.next() ? resultSet.getString(1) : null;
            }
        }
    }

    private int indexNameCount(String schema, String table, String indexName) throws Exception {
        return (int) countQuery("SELECT COUNT(DISTINCT INDEX_NAME) FROM information_schema.STATISTICS "
                + "WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ? AND INDEX_NAME = ?", schema, table, indexName);
    }

    private long countQuery(String sql, Object... args) throws Exception {
        try (Connection connection = DriverManager.getConnection(
                target.serverUrl(), target.user, target.password);
             PreparedStatement statement = connection.prepareStatement(sql)) {
            for (int i = 0; i < args.length; i++) {
                statement.setObject(i + 1, args[i]);
            }
            try (ResultSet resultSet = statement.executeQuery()) {
                return resultSet.next() ? resultSet.getLong(1) : 0L;
            }
        }
    }

    private record DbTarget(String hostPort, String user, String password) {

        static DbTarget fromClasspathProperties() {
            Properties properties = new Properties();
            try (InputStream in = AuthSessionMigrationIdempotencyTest.class
                    .getResourceAsStream("/application.properties")) {
                assertNotNull(in, "缺少 src/test/resources/application.properties");
                properties.load(in);
            } catch (Exception e) {
                throw new IllegalStateException("读取测试数据源配置失败", e);
            }
            String url = properties.getProperty("spring.datasource.url", "");
            Matcher matcher = JDBC_URL.matcher(url);
            if (!matcher.matches()) {
                throw new IllegalStateException("无法解析测试数据源 URL: " + url);
            }
            return new DbTarget(matcher.group(1),
                    properties.getProperty("spring.datasource.username", "root"),
                    properties.getProperty("spring.datasource.password", ""));
        }

        String serverUrl() {
            return "jdbc:mysql://" + hostPort + "/?useSSL=false&allowPublicKeyRetrieval=true"
                    + "&serverTimezone=Asia/Shanghai&characterEncoding=utf8&useUnicode=true";
        }

        String schemaUrl(String schema) {
            return "jdbc:mysql://" + hostPort + "/" + schema + "?useSSL=false&allowPublicKeyRetrieval=true"
                    + "&serverTimezone=Asia/Shanghai&characterEncoding=utf8&useUnicode=true";
        }
    }
}
