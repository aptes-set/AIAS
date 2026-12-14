package com.sentinel.sentinel_x.migration;

import java.io.InputStream;
import java.util.Map;
import java.util.Properties;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 读取 {@code src/test/resources/application.properties} 并**解析 Spring 占位符**。
 *
 * <p>为什么需要它：2026-12-14 起测试数据源改成
 * {@code ${MYSQL_HOST:127.0.0.1}:${MYSQL_PORT:3307}/...}（B1-04 让本机验证库能用
 * root/aiasroot 跑，而不是硬编码别人的密码）。纯 JUnit 的迁移测试不走 Spring，
 * 直接拿 {@link Properties} 读到的是**未解析**的 `${...}` 字面量，JDBC 会报
 * {@code Failed to parse the host:port pair '${MYSQL_HOST:127.0.0.1}:${MYSQL_PORT:3307}'}。</p>
 *
 * <p>规则与 Spring 一致：{@code ${NAME:default}} → 环境变量优先，缺失用 default；
 * 写成 {@code ${NAME}} 且环境变量缺失时保留原样（让失败信息指向配置本身）。</p>
 */
final class TestDatasourceProperties {

    private static final Pattern PLACEHOLDER = Pattern.compile("\\$\\{([^:}]+)(?::([^}]*))?}");

    private TestDatasourceProperties() {
    }

    static Properties load() {
        Properties raw = new Properties();
        try (InputStream in = TestDatasourceProperties.class
                .getResourceAsStream("/application.properties")) {
            if (in == null) {
                throw new IllegalStateException("缺少 src/test/resources/application.properties");
            }
            raw.load(in);
        } catch (Exception e) {
            throw new IllegalStateException("读取测试数据源配置失败", e);
        }
        Properties resolved = new Properties();
        for (Map.Entry<Object, Object> entry : raw.entrySet()) {
            resolved.setProperty(String.valueOf(entry.getKey()),
                    resolve(String.valueOf(entry.getValue())));
        }
        return resolved;
    }

    static String resolve(String value) {
        if (value == null || !value.contains("${")) {
            return value;
        }
        Matcher matcher = PLACEHOLDER.matcher(value);
        StringBuilder out = new StringBuilder();
        while (matcher.find()) {
            String name = matcher.group(1);
            String fallback = matcher.group(2);
            String fromEnv = System.getenv(name);
            String replacement;
            if (fromEnv != null && !fromEnv.isBlank()) {
                replacement = fromEnv;
            } else if (fallback != null) {
                replacement = fallback;
            } else {
                replacement = matcher.group(0);
            }
            matcher.appendReplacement(out, Matcher.quoteReplacement(replacement));
        }
        matcher.appendTail(out);
        return out.toString();
    }
}
