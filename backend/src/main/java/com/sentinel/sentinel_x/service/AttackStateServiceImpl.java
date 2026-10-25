package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.UpdateWrapper;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.dto.AttackStateClaimResult;
import com.sentinel.sentinel_x.dto.AttackStatePatchDTO;
import com.sentinel.sentinel_x.dto.AttackStateUpsertDTO;
import com.sentinel.sentinel_x.entity.AttackState;
import com.sentinel.sentinel_x.mapper.AttackStateMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

import java.time.LocalDateTime;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

@Service
@RequiredArgsConstructor
public class AttackStateServiceImpl implements AttackStateService {

    private static final Set<String> VALID_NODE_TYPES = Set.of("fact", "intent");
    private static final Set<String> VALID_STATUS =
            Set.of("pending", "verifying", "confirmed", "rejected", "needs_human");
    private static final ObjectMapper OM = new ObjectMapper();

    private final AttackStateMapper mapper;

    @Override
    public AttackState create(Long taskId, AttackStateUpsertDTO dto) {
        if (taskId == null || dto.getNodeId() == null || dto.getNodeId().isBlank()) {
            throw new BusinessException(400, "taskId/nodeId 不能为空");
        }
        if (!VALID_NODE_TYPES.contains(dto.getNodeType())) {
            throw new BusinessException(400, "nodeType 必须是 fact 或 intent");
        }
        if ("fact".equals(dto.getNodeType())
                && (dto.getFactType() == null || dto.getFactType().isBlank())) {
            throw new BusinessException(400, "fact 节点必须提供 factType");
        }

        QueryWrapper<AttackState> w = new QueryWrapper<>();
        w.eq("task_id", taskId).eq("node_id", dto.getNodeId());
        AttackState existing = mapper.selectOne(w);
        if (existing != null) return existing;

        AttackState s = new AttackState();
        s.setTaskId(taskId);
        s.setNodeType(dto.getNodeType());
        s.setNodeId(dto.getNodeId());
        s.setParentIds(dto.getParentIds());
        s.setContent(dto.getContent());
        s.setFactType(dto.getFactType());
        s.setSource(dto.getSource());
        s.setAttackPatternId(dto.getAttackPatternId());
        s.setVerificationPlan(dto.getVerificationPlan());
        s.setStatus("pending");
        s.setAttempts(0);
        s.setMaxAttempts(dto.getMaxAttempts() != null ? dto.getMaxAttempts() : 20);
        s.setTokenSpent(0);
        s.setElapsedMs(0);
        s.setVersion(0);
        s.setCreateTime(LocalDateTime.now());
        s.setUpdateTime(LocalDateTime.now());
        mapper.insert(s);
        return s;
    }

    @Override
    public AttackState get(Long taskId, String nodeId) {
        QueryWrapper<AttackState> w = new QueryWrapper<>();
        w.eq("task_id", taskId).eq("node_id", nodeId);
        return mapper.selectOne(w);
    }

    @Override
    public List<AttackState> list(Long taskId) {
        QueryWrapper<AttackState> w = new QueryWrapper<>();
        w.eq("task_id", taskId).orderByAsc("id");
        return mapper.selectList(w);
    }

    @Override
    public AttackState patch(Long taskId, String nodeId, AttackStatePatchDTO dto) {
        if (dto.getExpectedVersion() == null) {
            throw new BusinessException(400, "expectedVersion 必填");
        }
        if (dto.getStatus() != null && !VALID_STATUS.contains(dto.getStatus())) {
            throw new BusinessException(400, "status 非法：" + dto.getStatus());
        }
        AttackState current = get(taskId, nodeId);
        if (current == null) throw new BusinessException(404, "节点不存在");

        UpdateWrapper<AttackState> u = new UpdateWrapper<>();
        u.eq("task_id", taskId).eq("node_id", nodeId).eq("version", dto.getExpectedVersion());
        u.setSql("version = version + 1");
        u.set("update_time", LocalDateTime.now());
        if (dto.getStatus() != null) u.set("status", dto.getStatus());
        if (dto.getContent() != null) u.set("content", dto.getContent());
        if (dto.getFactType() != null) u.set("fact_type", dto.getFactType());
        if (dto.getVerificationPlan() != null) u.set("verification_plan", toJson(dto.getVerificationPlan()));
        if (dto.getConfidence() != null) u.set("confidence", dto.getConfidence());
        if (dto.getEvidenceIds() != null) u.set("evidence_ids", toJson(dto.getEvidenceIds()));
        if (dto.getFindingIds() != null) u.set("finding_ids", toJson(dto.getFindingIds()));
        if (dto.getTokenSpent() != null) u.set("token_spent", dto.getTokenSpent());
        if (dto.getElapsedMs() != null) u.set("elapsed_ms", dto.getElapsedMs());
        if (dto.getAttempts() != null) u.set("attempts", dto.getAttempts());

        int rows = mapper.update(null, u);
        if (rows == 0) {
            throw new BusinessException(409,
                    "版本冲突：expectedVersion=" + dto.getExpectedVersion() + "，请重试");
        }
        return get(taskId, nodeId);
    }

    @Override
    public AttackStateClaimResult claim(Long taskId, String nodeId) {
        AttackState current = get(taskId, nodeId);
        if (current == null) return AttackStateClaimResult.fail("NOT_FOUND");
        if (!"pending".equals(current.getStatus())) {
            return AttackStateClaimResult.fail("STATUS_NOT_PENDING:" + current.getStatus());
        }
        if (current.getAttempts() >= current.getMaxAttempts()) {
            return AttackStateClaimResult.fail("MAX_ATTEMPTS_EXCEEDED");
        }

        UpdateWrapper<AttackState> u = new UpdateWrapper<>();
        u.eq("task_id", taskId).eq("node_id", nodeId).eq("status", "pending");
        u.set("status", "verifying");
        u.setSql("attempts = attempts + 1, version = version + 1");
        u.set("update_time", LocalDateTime.now());

        int rows = mapper.update(null, u);
        if (rows == 0) return AttackStateClaimResult.fail("CLAIM_RACE_LOST");
        return AttackStateClaimResult.ok(get(taskId, nodeId));
    }

    @Override
    public AttackState nextClaimable(Long taskId) {
        QueryWrapper<AttackState> w = new QueryWrapper<>();
        w.eq("task_id", taskId)
         .eq("node_type", "intent")
         .eq("status", "pending")
         .apply("attempts < max_attempts")
         .orderByAsc("id")
         .last("LIMIT 1");
        return mapper.selectOne(w);
    }

    @Override
    public Map<String, Object> reapStale(Long taskId, int staleMinutes) {
        LocalDateTime threshold = LocalDateTime.now().minusMinutes(Math.max(1, staleMinutes));
        QueryWrapper<AttackState> w = new QueryWrapper<>();
        w.eq("node_type", "intent")
         .eq("status", "verifying")
         .lt("update_time", threshold);
        if (taskId != null && taskId > 0) {
            w.eq("task_id", taskId);
        }
        List<AttackState> stale = mapper.selectList(w);

        int returned = 0, rejected = 0;
        for (AttackState s : stale) {
            int attempts = s.getAttempts() == null ? 0 : s.getAttempts();
            int max = s.getMaxAttempts() == null ? 20 : s.getMaxAttempts();
            String newStatus = attempts < max ? "pending" : "rejected";

            UpdateWrapper<AttackState> u = new UpdateWrapper<>();
            u.eq("id", s.getId())
             .eq("version", s.getVersion())
             .eq("status", "verifying")
             .set("status", newStatus)
             .setSql("version = version + 1")
             .set("update_time", LocalDateTime.now());
            int rows = mapper.update(null, u);
            if (rows > 0) {
                if ("pending".equals(newStatus)) returned++;
                else rejected++;
            }
        }

        Map<String, Object> resp = new HashMap<>();
        resp.put("scanned", stale.size());
        resp.put("returned", returned);
        resp.put("rejected", rejected);
        return resp;
    }

    private static String toJson(Object o) {
        try { return OM.writeValueAsString(o); }
        catch (Exception e) { throw new BusinessException(500, "JSON 序列化失败: " + e.getMessage()); }
    }
}