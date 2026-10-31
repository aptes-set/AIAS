package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.ApprovalCreateDTO;
import com.sentinel.sentinel_x.entity.ApprovalRequest;
import com.sentinel.sentinel_x.mapper.ApprovalRequestMapper;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/**
 * 审批服务实现（P1）。
 *
 * <p>安全约定：</p>
 * <ul>
 *   <li>只有 {@code user_id} 本人能决策；</li>
 *   <li>过期的 pending 一律先标 expired，再按"已处理"拒绝；</li>
 *   <li>拒绝必须写原因（审计），批准可空；</li>
 *   <li>决策是一次性状态迁移，已决策的不允许改判。</li>
 * </ul>
 */
@Service
public class ApprovalServiceImpl implements ApprovalService {

    static final Set<String> RISK_LEVELS = Set.of("low", "medium", "high", "critical");
    static final Set<String> SCOPES = Set.of("once", "task");
    static final long DEFAULT_TTL_SECONDS = 30 * 60;

    private final ApprovalRequestMapper mapper;

    public ApprovalServiceImpl(ApprovalRequestMapper mapper) {
        this.mapper = mapper;
    }

    @Override
    @Transactional
    public ApprovalRequest create(ApprovalCreateDTO dto, Long userId) {
        String risk = dto.getRiskLevel() == null || dto.getRiskLevel().isBlank()
                ? "high" : dto.getRiskLevel();
        if (!RISK_LEVELS.contains(risk)) {
            throw new BusinessException(ErrorCode.PARAM_ERROR,
                    "riskLevel 只能是 " + String.join("/", RISK_LEVELS));
        }
        // 同一任务/动作已有 pending：直接复用，避免编排器每次重试都插一条
        QueryWrapper<ApprovalRequest> pending = new QueryWrapper<>();
        pending.eq("task_id", dto.getTaskId())
                .eq("action", dto.getAction())
                .eq("status", "pending")
                .and(w -> w.isNull("expires_at").or().gt("expires_at", LocalDateTime.now()))
                .orderByDesc("create_time")
                .last("LIMIT 1");
        ApprovalRequest existing = mapper.selectOne(pending);
        if (existing != null) {
            return existing;
        }
        ApprovalRequest entity = new ApprovalRequest();
        entity.setTaskId(dto.getTaskId());
        entity.setUserId(userId);
        entity.setPhase(dto.getPhase());
        entity.setStepId(dto.getStepId());
        entity.setAction(dto.getAction());
        entity.setRiskLevel(risk);
        // 审计 A2-5：落库前统一脱敏，不依赖调用方自觉
        entity.setPayload(dto.getPayload() == null
                ? null : com.sentinel.sentinel_x.utils.SecretRedactor.redact(dto.getPayload()));
        entity.setStatus("pending");
        entity.setScope("once");
        long ttl = dto.getExpiresInSeconds() == null ? DEFAULT_TTL_SECONDS : dto.getExpiresInSeconds();
        entity.setExpiresAt(ttl <= 0 ? null : LocalDateTime.now().plusSeconds(ttl));
        mapper.insert(entity);
        return entity;
    }

    @Override
    public ApprovalRequest get(Long id, Long userId) {
        ApprovalRequest entity = mapper.selectById(id);
        if (entity == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "审批不存在");
        }
        if (!entity.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "无权查看该审批");
        }
        return entity;
    }

    @Override
    public List<ApprovalRequest> listByTask(Long taskId, Long userId, String status) {
        expireStale(taskId, userId);
        QueryWrapper<ApprovalRequest> wrapper = new QueryWrapper<>();
        wrapper.eq("task_id", taskId).eq("user_id", userId);
        if (status != null && !status.isBlank()) {
            wrapper.eq("status", status);
        }
        wrapper.orderByDesc("create_time");
        return mapper.selectList(wrapper);
    }

    @Override
    public List<ApprovalRequest> listPending(Long userId) {
        // 审计 A2-4：只扫本人，避免一个用户的列表触发全库更新
        expireStale(null, userId);
        return mapper.selectList(new QueryWrapper<ApprovalRequest>()
                .eq("user_id", userId)
                .eq("status", "pending")
                .orderByAsc("expires_at"));
    }

    @Override
    @Transactional
    public ApprovalRequest decide(Long id, String decision, String reason, Long userId) {
        return decide(id, decision, reason, "once", userId);
    }

    @Override
    @Transactional
    public ApprovalRequest decide(Long id, String decision, String reason, String scope, Long userId) {
        String target = normalizeDecision(decision);
        String normalizedScope = scope == null || scope.isBlank() ? "once" : scope.trim().toLowerCase(Locale.ROOT);
        if (!SCOPES.contains(normalizedScope)) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "scope 只能是 once/task");
        }
        ApprovalRequest entity = get(id, userId);

        if ("pending".equals(entity.getStatus()) && isExpired(entity)) {
            entity.setStatus("expired");
            mapper.updateById(entity);
        }
        if (!"pending".equals(entity.getStatus())) {
            throw new BusinessException(ErrorCode.PARAM_ERROR,
                    "该审批已处理（当前状态：" + entity.getStatus() + "）");
        }
        if ("rejected".equals(target) && (reason == null || reason.isBlank())) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "拒绝必须填写原因");
        }

        entity.setStatus(target);
        entity.setScope(normalizedScope);
        entity.setDecidedBy(userId);
        entity.setDecidedAt(LocalDateTime.now());
        entity.setReason(reason);
        mapper.updateById(entity);
        return entity;
    }

    @Override
    @Transactional
    public ApprovalRequest consume(Long id, Long userId) {
        ApprovalRequest entity = get(id, userId);
        if (!"approved".equals(entity.getStatus())) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "只有已批准的审批才能消费");
        }
        if (!"once".equals(entity.getScope()) || entity.getConsumedAt() != null) {
            return entity; // task / 已消费：幂等
        }
        entity.setConsumedAt(LocalDateTime.now());
        mapper.updateById(entity);
        return entity;
    }

    @Override
    @Transactional
    public int expireStale(Long taskId, Long userId) {
        QueryWrapper<ApprovalRequest> wrapper = new QueryWrapper<>();
        wrapper.eq("status", "pending")
                .isNotNull("expires_at")
                .lt("expires_at", LocalDateTime.now());
        if (taskId != null) {
            wrapper.eq("task_id", taskId);
        }
        if (userId != null) {
            wrapper.eq("user_id", userId);
        }
        List<ApprovalRequest> stale = mapper.selectList(wrapper);
        for (ApprovalRequest item : stale) {
            item.setStatus("expired");
            item.setReason(item.getReason() == null || item.getReason().isBlank()
                    ? "超时未处理，按拒绝处理" : item.getReason());
            mapper.updateById(item);
        }
        return stale.size();
    }

    // ---------------------------------------------------------------- 内部

    private static String normalizeDecision(String decision) {
        String value = decision == null ? "" : decision.trim().toLowerCase(Locale.ROOT);
        if (value.equals("approve") || value.equals("approved") || value.equals("allow")) {
            return "approved";
        }
        if (value.equals("reject") || value.equals("rejected") || value.equals("deny")) {
            return "rejected";
        }
        throw new BusinessException(ErrorCode.PARAM_ERROR, "decision 只能是 approve/reject");
    }

    private static boolean isExpired(ApprovalRequest entity) {
        return entity.getExpiresAt() != null && entity.getExpiresAt().isBefore(LocalDateTime.now());
    }
}
