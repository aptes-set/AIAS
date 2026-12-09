package com.sentinel.sentinel_x.tenant;

import java.util.ArrayList;
import java.util.List;

/**
 * 一次内部调用携带的租户身份（对应 AI 侧的 {@code RetrievalActor}）。
 *
 * <p>取值规则（写死在代码里，见 docs/evidence/acceptance/tenant-decisions.md）：</p>
 * <ul>
 *   <li>任务挂在交战下 → {@code engagement:<id>}</li>
 *   <li>无交战的任务 / 系统级调用 → {@code public}</li>
 *   <li>拿不到任何身份 → 不构造本对象（AI 侧 fail-closed，不静默降级成 public）</li>
 * </ul>
 *
 * <p>本类是纯数据，不做校验；归属与状态校验在 {@code TaskRuntimeServiceImpl.create}。</p>
 */
public record TenantContext(String tenant, List<String> roles) {

    public static final String PUBLIC_TENANT = "public";
    public static final String ENGAGEMENT_PREFIX = "engagement:";

    public TenantContext {
        tenant = (tenant == null || tenant.isBlank()) ? PUBLIC_TENANT : tenant.trim();
        roles = roles == null ? List.of() : List.copyOf(roles);
    }

    /** engagement_id → 租户名；NULL（无交战任务）落到 public。 */
    public static String tenantOf(Long engagementId) {
        return engagementId == null ? PUBLIC_TENANT : ENGAGEMENT_PREFIX + engagementId;
    }

    /** 从租户名反解交战 id；非 engagement: 前缀返回 null。 */
    public static Long engagementOf(String tenant) {
        String text = tenant == null ? "" : tenant.trim();
        if (!text.startsWith(ENGAGEMENT_PREFIX)) {
            return null;
        }
        try {
            return Long.parseLong(text.substring(ENGAGEMENT_PREFIX.length()));
        } catch (NumberFormatException e) {
            return null;
        }
    }

    public static TenantContext of(Long engagementId, List<String> roles) {
        return new TenantContext(tenantOf(engagementId), roles);
    }

    /** 系统内部调用（无用户上下文）：租户照旧，角色为空。 */
    public static TenantContext system(Long engagementId) {
        return new TenantContext(tenantOf(engagementId), List.of());
    }

    /** X-Roles 头的值：逗号分隔，过滤空项。 */
    public String rolesHeader() {
        List<String> cleaned = new ArrayList<>();
        for (String role : roles) {
            if (role != null && !role.isBlank()) {
                cleaned.add(role.trim());
            }
        }
        return String.join(",", cleaned);
    }
}
