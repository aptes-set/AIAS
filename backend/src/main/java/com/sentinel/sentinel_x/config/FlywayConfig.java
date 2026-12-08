package com.sentinel.sentinel_x.config;

import org.flywaydb.core.Flyway;
import org.flywaydb.core.api.configuration.FluentConfiguration;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import javax.sql.DataSource;
import java.sql.Connection;
import java.sql.DatabaseMetaData;
import java.sql.ResultSet;

/**
 * Spring Boot 4 no longer auto-configures Flyway in this project's dependency
 * set, so the migration runner is explicit.
 *
 * Fresh DB: V1..V21 run.
 * Existing 8.0 DB created manually: baseline at V21, then migrate.
 */
@Configuration
public class FlywayConfig {

    @Bean
    public Flyway flyway(DataSource dataSource) {
        Flyway flyway = Flyway.configure()
                .dataSource(dataSource)
                .locations("classpath:db/migration")
                .baselineOnMigrate(false)
                .validateOnMigrate(true)
                .cleanDisabled(true)
                .load();

        if (flyway.info().current() == null && hasTable(dataSource, "user_account")) {
            FluentConfiguration baseline = Flyway.configure()
                    .dataSource(dataSource)
                    .baselineVersion("21");
            baseline.load().baseline();
        }
        flyway.migrate();
        return flyway;
    }

    private boolean hasTable(DataSource dataSource, String table) {
        try (Connection connection = dataSource.getConnection()) {
            DatabaseMetaData meta = connection.getMetaData();
            try (ResultSet tables = meta.getTables(
                    connection.getCatalog(), null, table, new String[]{"TABLE"})) {
                return tables.next();
            }
        } catch (Exception ignored) {
            return false;
        }
    }
}
