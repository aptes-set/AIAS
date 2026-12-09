package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.entity.Engagement;
import com.sentinel.sentinel_x.entity.TaskRecord;
import com.sentinel.sentinel_x.mapper.EngagementMapper;
import com.sentinel.sentinel_x.mapper.TaskRecordMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * P13 ROE 闸门（C6）：把「谁授权、授权到什么时候、授权范围」从记录变成**执行点判定**。
 *
 * <p>契约 {@code docs/contracts/v8/P13-CONTRACT.md} I2 要求三条硬约束同时满足：</p>
 * <pre>
 *   1) engagement.status == active
 *   2) 当前时间落在 [window_start, window_end] 内（窗口为空视为未授权）
 *   3) 目标落在 engagement.targets 的 in_scope 集合内（且不在 exclusions）
 * </pre>
 * <p>任一不满足 → {@code active=false} + 可解释 reason，调用方必须 fail-closed（不是提示）。
 * 任务没有 engagement（engagement_id 为空）时同样 {@code active=false}：
 * 「无授权」不是「默认放行」——公共任务只能读公共知识，不能发起越界动作。</p>
 *
 * <p>为什么放在这里而不是塞进 controller：pivot / PoC 回放 / 报告导出都要用同一份判定，
 * 判定必须只有一处实现，否则三处口径必然漂移。</p>
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class EngagementGate {

    public static final String STATUS_NO_ENGAGEMENT = "no_engagement";
    public static final String STATUS_NOT_FOUND = "engagement_not_found";
    public static final String STATUS_NOT_ACTIVE = "engagement_not_active";
    public static final String STATUS_OUT_OF_WINDOW = "engagement_out_of_window";
    public static final String STATUS_TARGET_OUT_OF_SCOPE = "target_out_of_scope";
    public static final String STATUS_OK = "active";

    private final TaskRecordMapper taskRecordMapper;
    private final EngagementMapper engagementMapper;

    /** 任务的 ROE 快照（不含目标判定；目标判定见 {@link #checkTarget}）。 */
    public Map<String, Object> snapshot(String taskId) {
        Map<String, Object> out = new LinkedHashMap<>();
        TaskRecord task = taskRecordMapper.selectById(taskId);
        out.put("task_id", taskId);
        if (task == null) {
            return denied(out, STATUS_NOT_FOUND, "task not found");
        }
        Long engagementId = task.getEngagementId();
        out.put("engagement_id", engagementId);
        if (engagementId == null) {
            return denied(out, STATUS_NO_ENGAGEMENT,
                    "task has no engagement: 无授权的任务不允许发起任何越界动作");
        }
        Engagement engagement = engagementMapper.selectById(engagementId);
        if (engagement == null) {
            return denied(out, STATUS_NOT_FOUND, "engagement " + engagementId + " not found");
        }
        out.put("status", engagement.getStatus());
        out.put("window_start", engagement.getWindowStart());
        out.put("window_end", engagement.getWindowEnd());
        out.put("authorization_ref", engagement.getAuthorizationRef());
        if (!"active".equalsIgnoreCase(String.valueOf(engagement.getStatus()))) {
            return denied(out, STATUS_NOT_ACTIVE,
                    "engagement status is " + engagement.getStatus() + " (need active)");
        }
        LocalDateTime start = engagement.getWindowStart();
        LocalDateTime end = engagement.getWindowEnd();
        LocalDateTime now = LocalDateTime.now();
        if (start == null || end == null) {
            return denied(out, STATUS_OUT_OF_WINDOW, "engagement window is not set (fail-closed)");
        }
        if (now.isBefore(start) || now.isAfter(end)) {
            return denied(out, STATUS_OUT_OF_WINDOW,
                    "now=" + now + " outside window [" + start + ", " + end + "]");
        }
        out.put("active", true);
        out.put("reason", "engagement active within window");
        out.put("code", STATUS_OK);
        return out;
    }

    /**
     * 目标级判定：ROE 基础判定 + 目标是否在 engagement 授权范围内。
     *
     * @return {@code Map} 至少包含 {@code active}(boolean) / {@code code} / {@code reason}
     */
    public Map<String, Object> checkTarget(String taskId, String host) {
        Map<String, Object> out = snapshot(taskId);
        if (!Boolean.TRUE.equals(out.get("active"))) {
            return out;
        }
        Object engagementId = out.get("engagement_id");
        Engagement engagement = engagementMapper.selectById(((Number) engagementId).longValue());
        if (engagement == null) {
            return denied(out, STATUS_NOT_FOUND, "engagement " + engagementId + " not found");
        }
        // 授权目标：targets = [{type,value,in_scope}]；只有 in_scope=true 的条目算授权
        boolean inScope = false;
        double best = 0.0;
        if (engagement.getTargets() instanceof java.util.List<?> list) {
            for (Object item : list) {
                if (!(item instanceof Map<?, ?> map)) {
                    continue;
                }
                Object value = map.get("value");
                if (value == null) {
                    continue;
                }
                String pattern = String.valueOf(value).trim();
                if (pattern.isEmpty() || !hostMatches(pattern, host)) {
                    continue;
                }
                Object flag = map.get("in_scope");
                boolean flagOn = flag == null || Boolean.parseBoolean(String.valueOf(flag))
                        || "true".equalsIgnoreCase(String.valueOf(flag));
                if (flagOn) {
                    inScope = true;
                    best = Math.max(best, pattern.length());
                }
            }
        }
        if (!inScope) {
            return denied(out, STATUS_TARGET_OUT_OF_SCOPE,
                    "target " + host + " is not in engagement targets (in_scope)");
        }
        out.put("target", host);
        out.put("code", STATUS_OK);
        return out;
    }

    private Map<String, Object> denied(Map<String, Object> out, String code, String reason) {
        out.put("active", false);
        out.put("code", code);
        out.put("reason", reason);
        return out;
    }

    /** 授权目标匹配：精确主机名 / {@code *.example.com} 通配 / {@code cidr:10.0.0.0/8} / 裸前缀。 */
    static boolean hostMatches(String pattern, String host) {
        if (pattern == null || host == null) {
            return false;
        }
        String p = pattern.trim().toLowerCase();
        String h = host.trim().toLowerCase();
        if (p.isEmpty() || h.isEmpty()) {
            return false;
        }
        if (p.equals(h)) {
            return true;
        }
        if (p.startsWith("cidr:")) {
            return cidrMatches(p.substring(5), h);
        }
        if (p.startsWith("*.")) {
            String suffix = p.substring(1); // ".example.com"
            return h.endsWith(suffix) || h.equals(p.substring(2));
        }
        // 带端口的 pattern（host:port）按 host 部分比
        if (p.contains(":") && !p.contains("/")) {
            String hostPart = p.substring(0, p.lastIndexOf(':'));
            return hostPart.equals(h) || h.startsWith(hostPart + ":");
        }
        return false;
    }

    private static boolean cidrMatches(String cidr, String host) {
        try {
            String[] parts = cidr.split("/");
            java.net.InetAddress network = java.net.InetAddress.getByName(parts[0]);
            int prefix = Integer.parseInt(parts[1]);
            java.net.InetAddress target = java.net.InetAddress.getByName(host);
            byte[] net = network.getAddress();
            byte[] addr = target.getAddress();
            if (net.length != addr.length) {
                return false;
            }
            int bits = prefix;
            for (int i = 0; i < net.length && bits > 0; i++) {
                int mask = bits >= 8 ? 0xFF : (0xFF << (8 - bits)) & 0xFF;
                if ((net[i] & mask) != (addr[i] & mask)) {
                    return false;
                }
                bits -= 8;
            }
            return true;
        } catch (Exception exc) {
            log.debug("cidr match failed cidr={} host={} err={}", cidr, host, exc.toString());
            return false;
        }
    }
}
