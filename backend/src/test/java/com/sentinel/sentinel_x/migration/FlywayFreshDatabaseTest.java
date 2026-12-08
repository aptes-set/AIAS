package com.sentinel.sentinel_x.migration;

import org.flywaydb.core.Flyway;
import org.flywaydb.core.api.output.MigrateResult;
import org.junit.jupiter.api.Test;

import java.io.InputStream;
import java.net.URL;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.Statement;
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
 * P2-01：Flyway 空库验收（纯 JUnit，不启动 Spring 上下文）。
 *
 * <p>做法：用测试数据源（aias_test）的连接信息新建一个随机 schema，对
 * {@code classpath:db/migration} 执行 migrate，断言任务域 9 张表 + flyway_schema_history
 * 存在；再 migrate 一次必须 0 个新版本、不报错；最后 DROP schema，不留垃圾库。</p>
 */
class FlywayFreshDatabaseTest {

    private static final List<String> REQUIRED_TABLES = List.of(
            "task",
            "task_event",
            "task_scope",
            "task_transition",
            "task_report",
            "task_tree",
            "task_attempt",
            "task_evidence",
            "task_finding"
    );

    private static final Pattern JDBC_URL = Pattern.compile("^jdbc:mysql://([^/]+)/([^?]*)\\??(.*)$");

    private final DbTarget target = DbTarget.fromClasspathProperties();

    @Test
    void freshSchemaMigratesAllTaskTablesAndSecondMigrateIsNoOp() throws Exception {
        String schema = "aias_flyway_fresh_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        int migrationFiles = migrationFileCount();
        assertTrue(migrationFiles >= 6, "migration 文件数量异常: " + migrationFiles);

        try {
            createSchema(schema);
            Flyway flyway = Flyway.configure()
                    .dataSource(target.schemaUrl(schema), target.user, target.password)
                    .locations("classpath:db/migration")
                    .cleanDisabled(true)
                    .load();

            MigrateResult first = flyway.migrate();
            assertTrue(first.success, "空库 migrate 必须成功");
            assertEquals(migrationFiles, first.migrationsExecuted,
                    "空库应执行全部版本化脚本（V1 + V18..V22）");

            for (String table : REQUIRED_TABLES) {
                assertTrue(tableExists(schema, table), "空库 migrate 后缺少表: " + table);
            }
            assertEquals(migrationFiles, historyCount(schema), "flyway_schema_history 记录数应与脚本数一致");
            assertEquals(1, appliedVersionCount(schema, "22"), "V22 必须被记录为已应用");

            MigrateResult second = flyway.migrate();
            assertTrue(second.success, "重复 migrate 不能报错");
            assertEquals(0, second.migrationsExecuted, "重复启动不能重复执行");
            assertEquals(migrationFiles, historyCount(schema), "重复启动不能新增 history 记录");
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void v22AddsOnlyMissingIndexesAndDoesNotDuplicateExistingOnes() throws Exception {
        String schema = "aias_flyway_fresh_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        try {
            createSchema(schema);
            Flyway flyway = Flyway.configure()
                    .dataSource(target.schemaUrl(schema), target.user, target.password)
                    .locations("classpath:db/migration")
                    .load();
            flyway.migrate();

            // V22 真正新增的复合索引：task(state, updated_at)。
            assertEquals("state,updated_at", indexColumns(schema, "task", "idx_task_state_updated"),
                    "V22 应新增 task(state, updated_at) 索引");

            // 已有等价索引不能被重复创建：task_event 上覆盖 (task_id, seq) 的索引只能有一个，
            // 且 V22 不应再新增同名补丁索引。
            assertEquals(1, equivalentIndexCount(schema, "task_event", "task_id,seq%"),
                    "task_event(task_id, seq) 已由 uk_event_task_seq 覆盖，V22 不能重复建");
            assertEquals(0, indexNameCount(schema, "task_event", "idx_event_task_seq"),
                    "V22 的等价索引判定失败：重复创建了 task_event(task_id, seq)");
            assertTrue(equivalentIndexCount(schema, "task_attempt", "task_id%") >= 1,
                    "task_attempt(task_id) 应有最左前缀索引");
            assertEquals(0, indexNameCount(schema, "task_attempt", "idx_attempt_task"),
                    "V22 的等价索引判定失败：重复创建了 task_attempt(task_id)");
        } finally {
            dropSchema(schema);
        }
    }

    // ------------------------------------------------------------------ helpers

    private int migrationFileCount() throws Exception {
        URL url = getClass().getClassLoader().getResource("db/migration");
        assertNotNull(url, "classpath:db/migration 不存在");
        Path dir = Paths.get(url.toURI());
        try (Stream<Path> files = Files.list(dir)) {
            return (int) files.map(path -> path.getFileName().toString())
                    .filter(name -> name.matches("V\\d+__.*\\.sql"))
                    .count();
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
            // 清理失败不应掩盖真正的断言错误
        }
    }

    private boolean tableExists(String schema, String table) throws Exception {
        return countQuery(
                "SELECT COUNT(*) FROM information_schema.TABLES "
                        + "WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?",
                schema, table) > 0;
    }

    private int historyCount(String schema) throws Exception {
        return (int) countQuery("SELECT COUNT(*) FROM `" + schema + "`.flyway_schema_history");
    }

    private int appliedVersionCount(String schema, String version) throws Exception {
        return (int) countQuery("SELECT COUNT(*) FROM `" + schema + "`.flyway_schema_history "
                + "WHERE version = '" + version + "' AND success = 1");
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

    private int equivalentIndexCount(String schema, String table, String columnListPattern) throws Exception {        try (Connection connection = DriverManager.getConnection(
                target.schemaUrl(schema), target.user, target.password);
             PreparedStatement statement = connection.prepareStatement(
                     "SELECT COUNT(*) FROM ("
                             + "  SELECT INDEX_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) AS cols"
                             + "  FROM information_schema.STATISTICS"
                             + "  WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?"
                             + "  GROUP BY INDEX_NAME"
                             + ") idx WHERE idx.cols LIKE ?")) {
            statement.setString(1, schema);
            statement.setString(2, table);
            statement.setString(3, columnListPattern);
            try (ResultSet resultSet = statement.executeQuery()) {
                return resultSet.next() ? resultSet.getInt(1) : 0;
            }
        }
    }

    private int indexNameCount(String schema, String table, String indexName) throws Exception {
        return (int) countQuery(
                "SELECT COUNT(DISTINCT INDEX_NAME) FROM information_schema.STATISTICS "
                        + "WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ? AND INDEX_NAME = ?",
                schema, table, indexName);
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

    /**
     * 复用 src/test/resources/application.properties 里的测试数据源，避免测试库地址两处漂移。
     */
    private record DbTarget(String hostPort, String user, String password) {

        static DbTarget fromClasspathProperties() {
            Properties properties = new Properties();
            try (InputStream in = FlywayFreshDatabaseTest.class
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
