package com.sentinel.sentinel_x.utils;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * 敏感值脱敏器（P1 审计 A2-5）。
 *
 * <p>审批 payload、证据摘要、日志里都不应该出现明文凭据。调用方"负责脱敏"
 * 这种约定靠不住——一旦 AI 侧误传，就会落库。所以这里给一个统一实现，
 * 在 <b>落库前</b>做一次递归脱敏。</p>
 *
 * <p>策略：</p>
 * <ul>
 *   <li>按 <b>键名</b> 命中（password/secret/token/cookie/authorization/api key/私钥…）→ 值替换为 {@code ***};</li>
 *   <li>按 <b>值</b> 命中常见凭据格式（Bearer xxx、Basic xxx、JWT 三段式）→ 只保留前 6 位 + {@code ***};</li>
 *   <li>递归处理 Map / List；其它类型原样返回；null 安全。</li>
 * </ul>
 */
public final class SecretRedactor {

    public static final String MASK = "***";

    private static final Pattern SENSITIVE_KEY = Pattern.compile(
            "(?i)(pass(word|wd)?|passwd|secret|token|api[-_]?key|access[-_]?key|"
                    + "private[-_]?key|cookie|authorization|auth[-_]?header|session[-_]?id|"
                    + "credential|secret[-_]?key|bearer)");

    private static final Pattern BEARER = Pattern.compile("(?i)^(bearer|basic)\\s+\\S+$");
    private static final Pattern JWT = Pattern.compile("^[A-Za-z0-9_-]{8,}\\.[A-Za-z0-9_-]{8,}\\.[A-Za-z0-9_-]*$");

    private SecretRedactor() {
    }

    /** 递归脱敏。返回新对象，不修改入参。 */
    public static Object redact(Object value) {
        if (value == null) {
            return null;
        }
        if (value instanceof Map<?, ?> map) {
            Map<String, Object> out = new LinkedHashMap<>();
            for (Map.Entry<?, ?> entry : map.entrySet()) {
                String key = String.valueOf(entry.getKey());
                out.put(key, SENSITIVE_KEY.matcher(key).find()
                        ? maskValue(entry.getValue())
                        : redact(entry.getValue()));
            }
            return out;
        }
        if (value instanceof List<?> list) {
            List<Object> out = new ArrayList<>(list.size());
            for (Object item : list) {
                out.add(redact(item));
            }
            return out;
        }
        if (value instanceof String text) {
            return redactString(text);
        }
        return value;
    }

    /** 字符串：命中 Bearer/Basic/JWT 形态才脱敏，普通文本不动。 */
    public static String redactString(String text) {
        if (text == null || text.isEmpty()) {
            return text;
        }
        String trimmed = text.trim();
        if (BEARER.matcher(trimmed).matches() || JWT.matcher(trimmed).matches()) {
            return trimmed.substring(0, Math.min(6, trimmed.length())) + MASK;
        }
        return text;
    }

    /** 敏感键对应的值：整个替换掉（保留长度信息没有意义）。 */
    private static Object maskValue(Object value) {
        if (value == null) {
            return null;
        }
        if (value instanceof Map<?, ?> || value instanceof List<?>) {
            // 仍是结构化的，递归但整体打码，避免结构里再夹带
            return MASK;
        }
        String text = String.valueOf(value);
        return text.isEmpty() ? text : MASK;
    }

    /** 便捷方法：对键做一次判断（供测试与其它模块复用）。 */
    public static boolean isSensitiveKey(String key) {
        return key != null && SENSITIVE_KEY.matcher(key.toLowerCase(Locale.ROOT)).find();
    }
}
