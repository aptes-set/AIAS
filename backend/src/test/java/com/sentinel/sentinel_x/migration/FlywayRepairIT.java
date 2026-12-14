package com.sentinel.sentinel_x.migration;

import org.flywaydb.core.Flyway;
import org.flywaydb.core.api.output.RepairResult;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 升级工具：对「V1 checksum 已变更」的既有库执行 {@code flyway repair}。
 *
 * <p>为什么是一个受控线程而不是一条 maven 命令：本仓 pom 里**没有** flyway-maven-plugin
 * （只有 {@code flyway-core} 依赖），所以 `mvn flyway:repair` 跑不起来。这里用同一个
 * Flyway API 做同一件事：重写 `flyway_schema_history` 里的 checksum、删掉失败记录，
 * **不重放迁移、不改表、不动业务数据**。</p>
 *
 * <p>默认<b>跳过</b>（只在 {@code B1_FLYWAY_REPAIR=1} 时执行），否则每次 `mvn test`
 * 都会去改库，那就把「受控操作」变成了「测试副作用」。</p>
 *
 * <pre>
 * # 已有部署（V1 是旧 checksum）升级到 v39 之前跑一次：
 * $env:B1_FLYWAY_REPAIR='1'; $env:MYSQL_PORT='3307'; $env:MYSQL_PASSWORD='aiasroot'
 * # 目标库：MYSQL_DATABASE（默认 sentinel_x）或 MYSQL_TEST_DATABASE
 * mvn -o test -Dtest=FlywayRepairIT
 * </pre>
 */
class FlywayRepairIT {

    @Test
    void repairSchemaHistoryWhenExplicitlyAsked() throws Exception {
        Assumptions.assumeTrue("1".equals(System.getenv("B1_FLYWAY_REPAIR")),
                "未设置 B1_FLYWAY_REPAIR=1：这是一个手动执行的升级工具，不在测试里默认跑");

        DbTarget target = DbTarget.fromEnv();
        Flyway flyway = Flyway.configure()
                .dataSource(target.schemaUrl(), target.user, target.password)
                .locations("classpath:db/migration")
                .validateOnMigrate(false)   // repair 本身的目的就是修校验
                .cleanDisabled(true)
                .load();

        RepairResult result = flyway.repair();
        assertThat(result).isNotNull();
        assertThat(result.repairActions).isNotNull();
        assertThat(result.warnings).isNotNull();

        // repair 之后再 migrate：应当顺利（能往上走就往上走，v39 是当前最新）
        var migrated = flyway.migrate();
        assertThat(migrated.success).isTrue();
        System.out.printf("repair: actions=%s ; migrate: executed=%d now=%s%n",
                result.repairActions, migrated.migrationsExecuted,
                flyway.info().current().getVersion());
    }

    /** 从环境变量取目标库（MYSQL_TEST_DATABASE 优先，其次 MYSQL_DATABASE，最后 sentinel_x）。 */
    private record DbTarget(String host, String port, String schema, String user, String password) {

        static DbTarget fromEnv() {
            String host = env("MYSQL_HOST", "127.0.0.1");
            String port = env("MYSQL_PORT", "3306");
            String schema = firstNonNull(System.getenv("MYSQL_TEST_DATABASE"),
                    System.getenv("MYSQL_DATABASE"), "sentinel_x");
            return new DbTarget(host, port, schema,
                    env("MYSQL_USERNAME", "root"), env("MYSQL_PASSWORD", "root"));
        }

        String schemaUrl() {
            return "jdbc:mysql://" + host + ":" + port + "/" + schema
                    + "?useUnicode=true&characterEncoding=utf8&serverTimezone=Asia/Shanghai"
                    + "&useSSL=false&allowPublicKeyRetrieval=true";
        }

        private static String env(String key, String fallback) {
            String value = System.getenv(key);
            return (value == null || value.isBlank()) ? fallback : value;
        }

        private static String firstNonNull(String... values) {
            for (String v : values) {
                if (v != null && !v.isBlank()) {
                    return v;
                }
            }
            return "";
        }
    }
}
