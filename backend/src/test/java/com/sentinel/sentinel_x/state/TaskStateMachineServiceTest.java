package com.sentinel.sentinel_x.state;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.spring.MybatisSqlSessionFactoryBean;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.mapper.FindingStatusHistoryMapper;
import com.sentinel.sentinel_x.mapper.TaskStateMapper;
import com.sentinel.sentinel_x.mapper.TaskTransitionMapper;
import com.sentinel.sentinel_x.service.TaskStateMachineService;
import com.sentinel.sentinel_x.service.TaskStateMachineServiceImpl;
import com.zaxxer.hikari.HikariDataSource;
import org.apache.ibatis.session.SqlSessionFactory;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.mybatis.spring.mapper.MapperFactoryBean;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.annotation.EnableTransactionManagement;

import javax.sql.DataSource;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

/**
 * MySQL 侧状态机集成测试：<b>真 MySQL + 真 MyBatis-Plus Mapper + Spring @Transactional 代理</b>
 * （不是 Mock；用独立 schema {@code aias_b1_state}，Flyway 从 V1 迁到 V39 后跑）。
 *
 * <p>为什么不用 {@code @SpringBootTest}：全上下文会连 Redis / RabbitMQ，B1 的验证库只起了
 * MySQL；这里只装配 DataSource + MyBatis + 事务管理器 + {@link TaskStateMachineServiceImpl}，
 * 被测的 mapper SQL、乐观锁与事务边界都是真的。</p>
 *
 * <p>跳过策略与 {@code B1MysqlFlywayIT} 一致：没设 {@code MYSQL_PORT} 整类跳过（CI 无库时不得红）。
 * 本机验证：</p>
 * <pre>
 * MYSQL_HOST=127.0.0.1 MYSQL_PORT=3307 MYSQL_USERNAME=root MYSQL_PASSWORD=aiasroot \
 *   mvn -o test -Dtest=TaskStateMachineServiceTest
 * </pre>
 * <p>schema 可用 {@code B1_STATE_SCHEMA} 覆盖，默认 {@code aias_b1_state}；<b>不会</b> clean 业务库
 * {@code aias}。</p>
 */
class TaskStateMachineServiceTest {

    private static final String ENV_PORT = "MYSQL_PORT";
    private static final AtomicLong FINDING_ID_SEQ =
            new AtomicLong(System.currentTimeMillis() * 1000L);

    private static String schemaUrl;
    private static String user;
    private static String password;
    private static AnnotationConfigApplicationContext context;
    private static TaskStateMachineService service;
    private static JdbcTemplate jdbc;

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

    @BeforeAll
    static void setUp() throws Exception {
        Assumptions.assumeTrue(System.getenv(ENV_PORT) != null,
                "MYSQL_PORT 未设置：跳过真 MySQL 状态机验证（CI 无库时不该红）");
        user = env("MYSQL_USERNAME", "root");
        password = env("MYSQL_PASSWORD", "root");
        String schema = env("B1_STATE_SCHEMA", "aias_b1_state");
        schemaUrl = serverUrl().replace("/?", "/" + schema + "?");
        String server = serverUrl();

        // 独立 schema：clean + 全链迁移到 V39（复现空库部署；不碰 aias 业务库）
        try (java.sql.Connection conn = java.sql.DriverManager.getConnection(server, user, password);
             java.sql.Statement st = conn.createStatement()) {
            st.execute("CREATE DATABASE IF NOT EXISTS `" + schema
                    + "` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci");
        }
        Flyway flyway = Flyway.configure()
                .dataSource(schemaUrl, user, password)
                .locations("classpath:db/migration")
                .cleanDisabled(false)
                .baselineOnMigrate(false)
                .load();
        flyway.clean();
        flyway.migrate();

        context = new AnnotationConfigApplicationContext(StateMachineTestConfig.class);
        service = context.getBean(TaskStateMachineService.class);
        jdbc = new JdbcTemplate(context.getBean(DataSource.class));
    }

    @AfterAll
    static void tearDown() {
        if (context != null) {
            context.close();
            context = null;
        }
    }

    @Test
    void legalTransitionChainAndReplayAreConsistent() {
        String taskId = UUID.randomUUID().toString();
        Map<String, Object> initial = service.ensureTaskState(taskId);
        assertThat(initial.get("state")).isEqualTo("WAITING");
        assertThat(((Number) initial.get("version")).longValue()).isZero();
        // 幂等建行：第二次不覆盖、不报错
        assertThat(service.ensureTaskState(taskId).get("version")).isEqualTo(0L);

        assertThat(service.transition(taskId, "RUNNING", "tester", "start")).isTrue();
        assertThat(service.transition(taskId, "FINISHED", "tester", "done")).isTrue();
        assertThat(service.transition(taskId, "WAITING", "tester", "rerun")).isTrue();
        assertThat(service.transition(taskId, "RUNNING", "tester", "start again")).isTrue();
        assertThat(service.transition(taskId, "STOPPED", "tester", "cancel")).isTrue();
        assertThat(service.transition(taskId, "WAITING", "tester", "rerun after stop")).isTrue();

        Map<String, Object> now = service.currentState(taskId);
        assertThat(now.get("state")).isEqualTo("WAITING");
        assertThat(((Number) now.get("version")).longValue()).isEqualTo(6L);

        List<Map<String, Object>> history = service.replay(taskId);
        assertThat(history).hasSize(6);
        assertThat(history).extracting(m -> m.get("fromState"))
                .containsExactly("WAITING", "RUNNING", "FINISHED", "WAITING", "RUNNING", "STOPPED");
        assertThat(history).extracting(m -> m.get("toState"))
                .containsExactly("RUNNING", "FINISHED", "WAITING", "RUNNING", "STOPPED", "WAITING");
        assertThat(history.get(0).get("actor")).isEqualTo("tester");
        assertThat(history.get(0).get("reason")).isEqualTo("start");
        assertThat(jdbc.queryForObject(
                "SELECT COUNT(*) FROM task_transition WHERE task_id = ?", Integer.class, taskId))
                .isEqualTo(6);
    }

    @Test
    void illegalTransitionThrowsAndWritesNothing() {
        String taskId = UUID.randomUUID().toString();
        service.ensureTaskState(taskId);

        // WAITING -> FINISHED：没跑过怎么会跑完
        assertThatThrownBy(() -> service.transition(taskId, "FINISHED", "tester", "skip"))
                .isInstanceOf(BusinessException.class)
                .satisfies(e -> assertThat(((BusinessException) e).getCode())
                        .isEqualTo(ErrorCode.TASK_INVALID_TRANSITION))
                .hasMessageContaining("WAITING")
                .hasMessageContaining("FINISHED");
        // 未知目标状态
        assertThatThrownBy(() -> service.transition(taskId, "DONE", "tester", "bad word"))
                .isInstanceOf(BusinessException.class)
                .satisfies(e -> assertThat(((BusinessException) e).getCode())
                        .isEqualTo(ErrorCode.TASK_INVALID_TRANSITION));
        // actor 必填
        assertThatThrownBy(() -> service.transition(taskId, "RUNNING", "  ", "no actor"))
                .isInstanceOf(BusinessException.class)
                .satisfies(e -> assertThat(((BusinessException) e).getCode())
                        .isEqualTo(ErrorCode.PARAM_ERROR));

        // 非法迁移零写入：投影仍是 WAITING / version=0，没有历史行
        Map<String, Object> now = service.currentState(taskId);
        assertThat(now.get("state")).isEqualTo("WAITING");
        assertThat(((Number) now.get("version")).longValue()).isZero();
        assertThat(jdbc.queryForObject(
                "SELECT COUNT(*) FROM task_transition WHERE task_id = ?", Integer.class, taskId))
                .isZero();

        // 终态之间互不覆盖（第一个终态赢）
        assertThat(service.transition(taskId, "RUNNING", "tester", "start")).isTrue();
        assertThat(service.transition(taskId, "FINISHED", "tester", "done")).isTrue();
        assertThatThrownBy(() -> service.transition(taskId, "FAILED", "tester", "too late"))
                .isInstanceOf(BusinessException.class)
                .satisfies(e -> assertThat(((BusinessException) e).getCode())
                        .isEqualTo(ErrorCode.TASK_INVALID_TRANSITION));
        assertThat(service.currentState(taskId).get("state")).isEqualTo("FINISHED");
        assertThat(jdbc.queryForObject(
                "SELECT COUNT(*) FROM task_transition WHERE task_id = ?", Integer.class, taskId))
                .isEqualTo(2);
    }

    @Test
    void concurrentCasHasExactlyOneWinner() throws Exception {
        String taskId = UUID.randomUUID().toString();
        service.ensureTaskState(taskId);

        ExecutorService pool = Executors.newFixedThreadPool(2);
        CountDownLatch ready = new CountDownLatch(2);
        CountDownLatch start = new CountDownLatch(1);
        try {
            Callable<Boolean> attempt = () -> {
                ready.countDown();
                start.await(10, TimeUnit.SECONDS);
                return service.transition(taskId, "RUNNING",
                        "worker-" + Thread.currentThread().getId(), "race");
            };
            Future<Boolean> first = pool.submit(attempt);
            Future<Boolean> second = pool.submit(attempt);
            assertThat(ready.await(10, TimeUnit.SECONDS)).isTrue();
            start.countDown();
            boolean wonFirst = first.get(20, TimeUnit.SECONDS);
            boolean wonSecond = second.get(20, TimeUnit.SECONDS);

            // 两线程都读到 WAITING/version=0，CAS 只有一个 UPDATE 命中
            assertThat(wonFirst ^ wonSecond)
                    .as("并发 CAS 必须恰好一个成功：first=%s second=%s", wonFirst, wonSecond)
                    .isTrue();
        } finally {
            pool.shutdownNow();
        }

        Map<String, Object> now = service.currentState(taskId);
        assertThat(now.get("state")).isEqualTo("RUNNING");
        assertThat(((Number) now.get("version")).longValue()).isEqualTo(1L);
        assertThat(jdbc.queryForObject(
                "SELECT COUNT(*) FROM task_transition WHERE task_id = ?", Integer.class, taskId))
                .isEqualTo(1);
        assertThat(service.replay(taskId)).hasSize(1);
    }

    @Test
    void replayThrowsWhenProjectionIsTampered() {
        String taskId = UUID.randomUUID().toString();
        service.ensureTaskState(taskId);
        assertThat(service.transition(taskId, "RUNNING", "tester", "start")).isTrue();

        // 绕过状态机直接改投影：task_transition 里最后一条只到 RUNNING
        jdbc.update("UPDATE task_state SET state = 'FINISHED' WHERE task_id = ?", taskId);

        assertThatThrownBy(() -> service.replay(taskId))
                .isInstanceOf(BusinessException.class)
                .satisfies(e -> assertThat(((BusinessException) e).getCode())
                        .isEqualTo(ErrorCode.TASK_CONFLICT))
                .hasMessageContaining("重放不一致");
    }

    @Test
    void transitionFindingUsesNineStatusWhitelistAndAppendsHistory() {
        long findingId = FINDING_ID_SEQ.incrementAndGet();

        assertThatThrownBy(() -> service.transitionFinding(findingId, "resolved", "tester"))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("resolved");
        // 非法状态不落历史
        assertThat(jdbc.queryForObject(
                "SELECT COUNT(*) FROM finding_status_history WHERE finding_id = ?",
                Integer.class, findingId)).isZero();

        Map<String, Object> first = service.transitionFinding(findingId, "triaged", "tester");
        assertThat(first.get("fromStatus")).isEqualTo("open");
        assertThat(first.get("toStatus")).isEqualTo("triaged");
        assertThat(first.get("changed")).isEqualTo(true);
        assertThat(((Number) first.get("historyId")).longValue()).isPositive();

        // 同状态重复提交不写历史
        Map<String, Object> repeated = service.transitionFinding(findingId, "triaged", "tester");
        assertThat(repeated.get("changed")).isEqualTo(false);
        assertThat(repeated.get("historyId")).isEqualTo(0L);

        Map<String, Object> second = service.transitionFinding(findingId, "confirmed", "tester");
        assertThat(second.get("fromStatus")).isEqualTo("triaged");
        assertThat(second.get("toStatus")).isEqualTo("confirmed");
        assertThat(second.get("changed")).isEqualTo(true);

        List<Map<String, Object>> rows = jdbc.queryForList(
                "SELECT from_status, to_status, actor FROM finding_status_history "
                        + "WHERE finding_id = ? ORDER BY id ASC", findingId);
        assertThat(rows).hasSize(2);
        assertThat(rows.get(0).get("from_status")).isEqualTo("open");
        assertThat(rows.get(0).get("to_status")).isEqualTo("triaged");
        assertThat(rows.get(1).get("from_status")).isEqualTo("triaged");
        assertThat(rows.get(1).get("to_status")).isEqualTo("confirmed");
        assertThat(rows.get(0).get("actor")).isEqualTo("tester");
    }

    // ------------------------------------------------------------------ 最小 Spring 装配

    @Configuration
    @EnableTransactionManagement
    static class StateMachineTestConfig {

        @Bean
        public DataSource dataSource() {
            HikariDataSource ds = new HikariDataSource();
            ds.setJdbcUrl(schemaUrl);
            ds.setUsername(user);
            ds.setPassword(password);
            ds.setMaximumPoolSize(8);
            ds.setPoolName("b1-state-test");
            return ds;
        }

        @Bean
        public SqlSessionFactory sqlSessionFactory(DataSource dataSource) throws Exception {
            MybatisSqlSessionFactoryBean bean = new MybatisSqlSessionFactoryBean();
            bean.setDataSource(dataSource);
            MybatisConfiguration configuration = new MybatisConfiguration();
            configuration.setMapUnderscoreToCamelCase(true);
            bean.setConfiguration(configuration);
            return bean.getObject();
        }

        @Bean
        public DataSourceTransactionManager transactionManager(DataSource dataSource) {
            return new DataSourceTransactionManager(dataSource);
        }

        @Bean
        public TaskStateMapper taskStateMapper(SqlSessionFactory sqlSessionFactory) throws Exception {
            return mapper(TaskStateMapper.class, sqlSessionFactory);
        }

        @Bean
        public TaskTransitionMapper taskTransitionMapper(SqlSessionFactory sqlSessionFactory)
                throws Exception {
            return mapper(TaskTransitionMapper.class, sqlSessionFactory);
        }

        @Bean
        public FindingStatusHistoryMapper findingStatusHistoryMapper(
                SqlSessionFactory sqlSessionFactory) throws Exception {
            return mapper(FindingStatusHistoryMapper.class, sqlSessionFactory);
        }

        @Bean
        public TaskStateMachineService taskStateMachineService(TaskStateMapper taskStateMapper,
                                                               TaskTransitionMapper taskTransitionMapper,
                                                               FindingStatusHistoryMapper historyMapper) {
            return new TaskStateMachineServiceImpl(taskStateMapper, taskTransitionMapper, historyMapper);
        }

        private static <T> T mapper(Class<T> type, SqlSessionFactory sqlSessionFactory) throws Exception {
            MapperFactoryBean<T> factory = new MapperFactoryBean<>(type);
            factory.setSqlSessionFactory(sqlSessionFactory);
            factory.afterPropertiesSet();
            return factory.getObject();
        }
    }
}
