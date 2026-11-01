package com.sentinel.sentinel_x.common;

/**
 * LLM-Core 任务使用 UUID，旧 6.0 表使用 Long。
 * 统一映射：UUID 前 15 个 hex 字符 -> 60-bit Long，读写同一命名空间。
 */
public final class TaskIdAlias {
    private TaskIdAlias() {}

    public static Long toLong(String raw) {
        if (raw == null || raw.isBlank()) return null;
        if (raw.matches("\\d+")) {
            try {
                return Long.parseLong(raw);
            } catch (NumberFormatException e) {
                return null;
            }
        }
        String hex = raw.replace("-", "");
        if (!hex.matches("[0-9a-fA-F]{15,}")) return null;
        try {
            return Long.parseLong(hex.substring(0, 15), 16);
        } catch (NumberFormatException e) {
            return null;
        }
    }
}
