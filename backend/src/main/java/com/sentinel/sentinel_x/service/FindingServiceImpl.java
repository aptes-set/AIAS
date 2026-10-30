package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.UpdateWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.dto.FindingCreateDTO;
import com.sentinel.sentinel_x.dto.FindingPatchDTO;
import com.sentinel.sentinel_x.dto.FindingTransitionDTO;
import com.sentinel.sentinel_x.entity.Finding;
import com.sentinel.sentinel_x.mapper.FindingMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;
import java.util.Set;

@Service
@RequiredArgsConstructor
public class FindingServiceImpl implements FindingService {

    private static final Set<String> VALID_SEVERITY = Set.of("critical", "high", "medium", "low", "info");
    private static final Set<String> VALID_STATUS =
            Set.of("candidate", "confirmed", "needs_human", "false_positive");
    private static final Set<String> VALID_VERIFIED = Set.of("auto", "human");
    private static final Map<String, Set<String>> ALLOWED_TRANSITIONS = Map.of(
            "candidate", Set.of("confirmed", "needs_human", "false_positive"),
            "needs_human", Set.of("confirmed", "false_positive"),
            "confirmed", Set.of(),
            "false_positive", Set.of()
    );
    private static final ObjectMapper OM = new ObjectMapper();

    private final FindingMapper mapper;

    @Override
    public Finding create(Long taskId, Long userId, FindingCreateDTO dto) {
        if (taskId == null || userId == null) throw new BusinessException(400, "taskId/userId 必填");
        requireNonBlank(dto.getVulnType(), "vulnType");
        requireNonBlank(dto.getSeverity(), "severity");
        requireNonBlank(dto.getLocationUrl(), "locationUrl");
        requireNonBlank(dto.getLocationMethod(), "locationMethod");
        requireNonBlank(dto.getTitle(), "title");
        requireNonBlank(dto.getDescription(), "description");
        if (!VALID_SEVERITY.contains(dto.getSeverity()))
            throw new BusinessException(400, "severity 非法：" + dto.getSeverity());
        if (dto.getConfidence() != null && (dto.getConfidence() < 0 || dto.getConfidence() > 1))
            throw new BusinessException(400, "confidence 必须在 [0,1]");

        String fp = dto.getFingerprint();
        if (fp == null || fp.isBlank()) {
            fp = autoFingerprint(taskId, dto);
        } else if (fp.length() != 64) {
            throw new BusinessException(400, "fingerprint 必须为 64 位 sha256");
        }

        QueryWrapper<Finding> w = new QueryWrapper<>();
        w.eq("task_id", taskId).eq("fingerprint", fp);
        Finding existing = mapper.selectOne(w);
        if (existing != null) return existing;

        Finding f = new Finding();
        f.setTaskId(taskId);
        f.setUserId(userId);
        f.setIntentId(dto.getIntentId());
        f.setReportId(dto.getReportId());
        f.setVulnType(dto.getVulnType());
        f.setSeverity(dto.getSeverity());
        f.setConfidence(dto.getConfidence());
        f.setLocationUrl(dto.getLocationUrl());
        f.setLocationMethod(dto.getLocationMethod());
        f.setLocationParam(dto.getLocationParam());
        f.setInjectionPoint(dto.getInjectionPoint());
        f.setTitle(dto.getTitle());
        f.setDescription(dto.getDescription());
        f.setAttackChain(dto.getAttackChain());
        f.setEvidenceIds(dto.getEvidenceIds());
        f.setPocCurl(dto.getPocCurl());
        f.setFixSuggestion(dto.getFixSuggestion());
        f.setReferenceUrls(dto.getReferenceUrls());
        f.setFingerprint(fp);
        f.setStatus("candidate");
        f.setVerifiedBy("auto");
        f.setCreateTime(LocalDateTime.now());
        f.setUpdateTime(LocalDateTime.now());
        mapper.insert(f);
        return f;
    }

    @Override
    public Finding get(Long taskId, Long id) {
        return get(taskId, id, null);
    }

    @Override
    public Finding get(Long taskId, Long id, Long userId) {
        QueryWrapper<Finding> w = new QueryWrapper<>();
        w.eq("task_id", taskId).eq("id", id);
        if (userId != null) {
            w.eq("user_id", userId);
        }
        return mapper.selectOne(w);
    }

    @Override
    public Finding getByFingerprint(Long taskId, String fingerprint) {
        QueryWrapper<Finding> w = new QueryWrapper<>();
        w.eq("task_id", taskId).eq("fingerprint", fingerprint);
        return mapper.selectOne(w);
    }

    @Override
    public List<Finding> list(Long taskId, String severity, String status, String vulnType) {
        return list(taskId, null, severity, status, vulnType);
    }

    @Override
    public List<Finding> list(Long taskId, Long userId, String severity, String status, String vulnType) {
        QueryWrapper<Finding> w = new QueryWrapper<>();
        w.eq("task_id", taskId);
        if (userId != null) {
            w.eq("user_id", userId);
        }
        if (severity != null && !severity.isBlank()) w.eq("severity", severity);
        if (status != null && !status.isBlank()) w.eq("status", status);
        if (vulnType != null && !vulnType.isBlank()) w.eq("vuln_type", vulnType);
        w.orderByDesc("id");
        return mapper.selectList(w);
    }

    @Override
    public IPage<Finding> page(Long taskId, Long userId, int pageNum, int pageSize,
                               String severity, String status, String vulnType) {
        int safePage = Math.max(1, pageNum);
        int safeSize = Math.min(Math.max(1, pageSize), 200);
        Page<Finding> page = new Page<>(safePage, safeSize);
        QueryWrapper<Finding> w = new QueryWrapper<>();
        w.eq("task_id", taskId);
        if (userId != null) {
            w.eq("user_id", userId);
        }
        if (severity != null && !severity.isBlank()) w.eq("severity", severity);
        if (status != null && !status.isBlank()) w.eq("status", status);
        if (vulnType != null && !vulnType.isBlank()) w.eq("vuln_type", vulnType);
        w.orderByDesc("id");
        return mapper.selectPage(page, w);
    }

    @Override
    public Finding patch(Long taskId, Long id, FindingPatchDTO dto) {
        return patch(taskId, id, dto, null);
    }

    @Override
    public Finding patch(Long taskId, Long id, FindingPatchDTO dto, Long userId) {
        Finding cur = get(taskId, id, userId);
        if (cur == null) throw new BusinessException(404, "finding 不存在");
        if (dto.getSeverity() != null && !VALID_SEVERITY.contains(dto.getSeverity()))
            throw new BusinessException(400, "severity 非法");
        if (dto.getConfidence() != null && (dto.getConfidence() < 0 || dto.getConfidence() > 1))
            throw new BusinessException(400, "confidence 越界");

        UpdateWrapper<Finding> u = new UpdateWrapper<>();
        u.eq("task_id", taskId).eq("id", id).eq("status", cur.getStatus());
        if (userId != null) u.eq("user_id", userId);
        u.set("update_time", LocalDateTime.now());
        if (dto.getSeverity() != null) u.set("severity", dto.getSeverity());
        if (dto.getConfidence() != null) u.set("confidence", dto.getConfidence());
        if (dto.getTitle() != null) u.set("title", dto.getTitle());
        if (dto.getDescription() != null) u.set("description", dto.getDescription());
        if (dto.getAttackChain() != null) u.set("attack_chain", toJson(dto.getAttackChain()));
        if (dto.getEvidenceIds() != null) u.set("evidence_ids", toJson(dto.getEvidenceIds()));
        if (dto.getPocCurl() != null) u.set("poc_curl", dto.getPocCurl());
        if (dto.getFixSuggestion() != null) u.set("fix_suggestion", dto.getFixSuggestion());
        if (dto.getReferenceUrls() != null) u.set("reference_urls", toJson(dto.getReferenceUrls()));
        if (dto.getInjectionPoint() != null) u.set("injection_point", dto.getInjectionPoint());

        int rows = mapper.update(null, u);
        if (rows == 0) throw new BusinessException(409, "并发冲突，请重试");
        return get(taskId, id, userId);
    }

    @Override
    public Finding transition(Long taskId, Long id, FindingTransitionDTO dto) {
        return transition(taskId, id, dto, null);
    }

    @Override
    public Finding transition(Long taskId, Long id, FindingTransitionDTO dto, Long userId) {
        requireNonBlank(dto.getToStatus(), "toStatus");
        if (!VALID_STATUS.contains(dto.getToStatus()))
            throw new BusinessException(400, "toStatus 非法");
        if (dto.getVerifiedBy() != null && !VALID_VERIFIED.contains(dto.getVerifiedBy()))
            throw new BusinessException(400, "verifiedBy 非法");

        Finding cur = get(taskId, id, userId);
        if (cur == null) throw new BusinessException(404, "finding 不存在");
        String from = dto.getFromStatus() != null ? dto.getFromStatus() : cur.getStatus();
        if (!from.equals(cur.getStatus()))
            throw new BusinessException(409, "状态已变化：当前 " + cur.getStatus() + "，请求基于 " + from);
        Set<String> allowed = ALLOWED_TRANSITIONS.getOrDefault(from, Set.of());
        if (!allowed.contains(dto.getToStatus()))
            throw new BusinessException(400, "非法状态转换：" + from + " -> " + dto.getToStatus());

        UpdateWrapper<Finding> u = new UpdateWrapper<>();
        u.eq("task_id", taskId).eq("id", id).eq("status", from);
        if (userId != null) u.eq("user_id", userId);
        u.set("status", dto.getToStatus());
        u.set("update_time", LocalDateTime.now());
        if (dto.getVerifiedBy() != null) u.set("verified_by", dto.getVerifiedBy());

        int rows = mapper.update(null, u);
        if (rows == 0) throw new BusinessException(409, "并发冲突：状态已被其他请求修改");
        return get(taskId, id, userId);
    }

    private static void requireNonBlank(String v, String name) {
        if (v == null || v.isBlank()) throw new BusinessException(400, name + " 必填");
    }

    private static String toJson(Object o) {
        try { return OM.writeValueAsString(o); }
        catch (Exception e) { throw new BusinessException(500, "JSON 序列化失败: " + e.getMessage()); }
    }

    private static String autoFingerprint(Long taskId, FindingCreateDTO dto) {
        String raw = taskId + "|" + dto.getVulnType() + "|" + dto.getLocationUrl()
                + "|" + dto.getLocationMethod() + "|" + (dto.getLocationParam() == null ? "" : dto.getLocationParam())
                + "|" + (dto.getInjectionPoint() == null ? "" : dto.getInjectionPoint());
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] h = md.digest(raw.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder(64);
            for (byte b : h) sb.append(String.format("%02x", b));
            return sb.toString();
        } catch (Exception e) {
            throw new BusinessException(500, "fingerprint 计算失败");
        }
    }
}