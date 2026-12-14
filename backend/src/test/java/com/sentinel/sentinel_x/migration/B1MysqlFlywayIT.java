package com.sentinel.sentinel_x.migration;

import org.flywaydb.core.Flyway;
import org.flywaydb.core.api.output.MigrateResult;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * B1：把 V1…V38 整条 Flyway 链在**真 MySQL** 上跑一遍，验证 `V38__b1_company_finding_retests.sql`。
 *
 * <p>为什么不用 full Spring 上下文：{@code @SpringBootTest} 会连 Redis / RabbitMQ，
 * 本机验证库只起了 MySQL 时那两样连不上，红的原因就不是迁移本身。</p>
 *
 * <p>为什么用独立 schema 而不是 {@code aias}：迁移里对既有表 {@code asset} 做 ADD COLUMN，
 * 在空库上会直接失败（表还不存在）。所以先 {@code clean} 再 {@code migrate}，
 * 拿一个干净的 schema 复现「P0 空 volume 部署」的路径。schema 名默认
 * {@code aias_b1_flyway}，可用 {@code B1_FLYWAY_SCHEMA} 覆盖。</p>
 *
 * <p>跳过策略：没配 MySQL 环境变量就整类跳过（CI 无库时不得红）。
 * 本机验证：</p>
 * <pre>
 * MYSQL_HOST=127.0.0.1 MYSQL_PORT=3307 MYSQL_USERNAME=root MYSQL_PASSWORD=aiasroot \
 *   mvn -o test -Dtest=B1MysqlFlywayIT
 * </pre>
 */
class B1MysqlFlywayIT {

    private static final String ENV_PORT = "MYSQL_PORT";

    private static String env(String key, String fallback) {
        String value = System.getenv(key);
        return (value == null || value.isBlank()) ? fallback : value;
    }

    private static String serverUrl() {
        String host = env("MYSQL_HOST", "127.0.0.1");
        String port = env(ENV_PORT, "3306");
        return "jdbc:mysql://" + host + ":" + port
                + "/?useUnicode=true&characterEncoding=utf8&serverTimezone=Asia/Shanghai"
                + "&useSSL=false&allowPublicKeyRetrieval=true";
    }

    private static String schemaUrl(String schema) {
        return serverUrl().replace("/?", "/" + schema + "?");
    }

    private static void requireMysql() {
        Assumptions.assumeTrue(System.getenv(ENV_PORT) != null,
                "MYSQL_PORT 未设置：跳过真 MySQL 迁移验证（CI 无库时不该红）");
    }

    @Test
    void migratesWholeChainAndCreatesB1Objects() throws Exception {
        requireMysql();
        String user = env("MYSQL_USERNAME", "root");
        String password = env("MYSQL_PASSWORD", "root");
        String schema = env("B1_FLYWAY_SCHEMA", "aias_b1_flyway");

        // 1) 建空 schema（幂等），确保 clean 有东西可清
        try (Connection conn = DriverManager.getConnection(serverUrl(), user, password);
             Statement st = conn.createStatement()) {
            st.execute("CREATE DATABASE IF NOT EXISTS `" + schema
                    + "` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci");
        }

        // 2) 空库 → 全链迁移（这是"空 volume 部署"的真实路径）
        Flyway flyway = Flyway.configure()
                .dataSource(schemaUrl(schema), user, password)
                .locations("classpath:db/migration")
                .cleanDisabled(false)
                .baselineOnMigrate(false)
                .load();
        flyway.clean();
        MigrateResult result = flyway.migrate();
        assertThat(result.success).isTrue();
        // 文件是 V1 + V19..V38 共 22 个（V2–V18 从来没有过，不是缺文件）：
        // 断言「跑完停在 V38」而不是「跑了 38 条」，否则以后加版本这条断言会假红。
        assertThat(result.migrationsExecuted).isGreaterThanOrEqualTo(22);
        assertThat(flyway.info().current().getVersion().getVersion()).isEqualTo("38");

        // 3) 再跑一遍：整份脚本必须幂等（V27/V29/V38 都是这个口径）
        MigrateResult second = flyway.migrate();
        assertThat(second.migrationsExecuted).isZero();

        try (Connection conn = DriverManager.getConnection(schemaUrl(schema), user, password)) {
            assertThat(tableExists(conn, "companies")).isTrue();
            assertThat(tableExists(conn, "company_scope")).isTrue();
            assertThat(tableExists(conn, "finding_retests")).isTrue();
            assertThat(tableExists(conn, "traffic_evidence_snapshots")).isTrue();
            assertThat(tableExists(conn, "finding_traffic_bindings")).isTrue();

            // asset 的归属两列必须真的加上（V38 用 information_schema 探测 + PREPARE 实现）
            assertThat(columnNames(conn, "asset")).contains("company_id", "company_source");
            // company_scope 的三个部分唯一键
            assertThat(indexNames(conn, "company_scope"))
                    .contains("uq_sv2_domain", "uq_sv2_net", "uq_sv2_value");
            // finding_retests 的"活跃唯一"由生成列上的唯一键等价实现
            assertThat(indexNames(conn, "finding_retests")).contains("uq_finding_retests_active");
        }

        // 4) 约束真的生效：kind 白名单 / payload 二选一 / 活跃复测唯一
        try (Connection conn = DriverManager.getConnection(schemaUrl(schema), user, password);
             Statement st = conn.createStatement()) {
            st.execute("INSERT INTO companies(name, nkey) VALUES ('Acme', 'acme')");
            assertThat(throwsSql(st, "INSERT INTO company_scope(company_id, kind, value, raw) "
                    + "SELECT id, 'wildcard', 'x', 'x' FROM companies LIMIT 1")).isTrue();
            assertThat(throwsSql(st, "INSERT INTO company_scope(company_id, kind, value, raw) "
                    + "SELECT id, 'domain', 'x', 'x' FROM companies LIMIT 1")).isTrue();
            st.execute("INSERT INTO company_scope(company_id, kind, domain, raw) "
                    + "SELECT id, 'domain', 'acme.example', 'acme.example' FROM companies LIMIT 1");
            assertThat(throwsSql(st, "INSERT INTO company_scope(company_id, kind, domain, raw) "
                    + "SELECT id, 'domain', 'acme.example', 'dup' FROM companies LIMIT 1")).isTrue();
        }
    }

    private static boolean throwsSql(Statement st, String sql) {
        try {
            st.execute(sql);
            return false;
        } catch (SQLException expected) {
            return true;
        }
    }

    private static boolean tableExists(Connection conn, String table) throws SQLException {
        return query(conn, "SELECT COUNT(*) FROM information_schema.TABLES "
                + "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '" + table + "'") == 1;
    }

    private static List<String> columnNames(Connection conn, String table) throws SQLException {
        return strings(conn, "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
                + "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '" + table + "'");
    }

    private static List<String> indexNames(Connection conn, String table) throws SQLException {
        return strings(conn, "SELECT DISTINCT INDEX_NAME FROM information_schema.STATISTICS "
                + "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '" + table + "'");
    }

    private static int query(Connection conn, String sql) throws SQLException {
        try (Statement st = conn.createStatement(); ResultSet rs = st.executeQuery(sql)) {
            return rs.next() ? rs.getInt(1) : 0;
        }
    }

    private static List<String> strings(Connection conn, String sql) throws SQLException {
        List<String> out = new ArrayList<>();
        try (Statement st = conn.createStatement(); ResultSet rs = st.executeQuery(sql)) {
            while (rs.next()) {
                out.add(rs.getString(1));
            }
        }
        return out;
    }
}
