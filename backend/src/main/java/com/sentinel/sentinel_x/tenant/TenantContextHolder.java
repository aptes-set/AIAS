package com.sentinel.sentinel_x.tenant;

/**
 * 当前线程的内部调用租户上下文（backend → AI）。
 *
 * <p>为什么用 ThreadLocal 而不是给 40 多个调用点加参数：
 * {@code AiServiceClient} 是单例，调用点分散在十几个 controller，逐个改签名会漏；
 * 由真正知道 taskId 的入口（如 {@code LocalLoginController}）设置一次，
 * 后续同线程的 AI 调用自动带上 <code>X-Tenant</code> / <code>X-Roles</code>。</p>
 *
 * <p>默认值故意是 {@code null}：没设就没有头，AI 侧按"无 actor"处理（fail-closed），
 * 不会因为这里兜底成 public 而绕过隔离。</p>
 */
public final class TenantContextHolder {

    private static final ThreadLocal<TenantContext> CURRENT = new ThreadLocal<>();

    private TenantContextHolder() {
    }

    public static void set(TenantContext context) {
        if (context == null) {
            CURRENT.remove();
        } else {
            CURRENT.set(context);
        }
    }

    public static TenantContext get() {
        return CURRENT.get();
    }

    /** 解析失败/不需要时的显式 public 上下文（只给"确实属于公共域"的调用方用）。 */
    public static TenantContext getOrPublic() {
        TenantContext current = CURRENT.get();
        return current != null ? current : TenantContext.system(null);
    }

    public static void clear() {
        CURRENT.remove();
    }
}
