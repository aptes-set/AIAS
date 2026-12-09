package com.sentinel.sentinel_x.tenant;

import com.sentinel.sentinel_x.entity.Role;
import com.sentinel.sentinel_x.entity.TaskRecord;
import com.sentinel.sentinel_x.mapper.RoleMapper;
import com.sentinel.sentinel_x.mapper.TaskRecordMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.List;

/**
 * 把"某个 task / engagement / user"翻译成内部调用要带的 {@link TenantContext}。
 *
 * <p>为什么集中一处：backend → AI 的调用点有几十个，如果每个 controller 自己拼
 * 租户名，迟早出现一半带一半不带；这里只认 task 表里的 engagement_id，口径唯一。</p>
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class TenantResolver {

    private final TaskRecordMapper taskMapper;
    private final RoleMapper roleMapper;

    /** 按 taskId 解析；task 不存在时返回 public 上下文（不抛，调用方只关心头）。 */
    public TenantContext forTask(String taskId) {
        if (taskId == null || taskId.isBlank()) {
            return new TenantContext(TenantContext.PUBLIC_TENANT, List.of());
        }
        return forTaskRecord(taskMapper.selectById(taskId));
    }

    public TenantContext forTaskRecord(TaskRecord task) {
        if (task == null) {
            return new TenantContext(TenantContext.PUBLIC_TENANT, List.of());
        }
        return new TenantContext(
                TenantContext.tenantOf(task.getEngagementId()),
                rolesOf(task.getUserId()));
    }

    public TenantContext forEngagement(Long engagementId, Long userId) {
        return new TenantContext(TenantContext.tenantOf(engagementId), rolesOf(userId));
    }

    /** 用户的角色码（role.role_code）；查不到返回空列表——AI 侧按"无角色"处理，不猜。 */
    public List<String> rolesOf(Long userId) {
        if (userId == null || userId <= 0) {
            return List.of();
        }
        try {
            List<Role> roles = roleMapper.selectRolesByUserId(userId);
            List<String> codes = new ArrayList<>();
            for (Role role : roles == null ? List.<Role>of() : roles) {
                if (role != null && role.getRoleCode() != null && !role.getRoleCode().isBlank()) {
                    codes.add(role.getRoleCode().trim());
                }
            }
            return codes;
        } catch (Exception e) {
            log.warn("角色解析失败 userId={} err={}", userId, e.getMessage());
            return List.of();
        }
    }
}
