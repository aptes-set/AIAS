package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.TargetProfileDTO;
import com.sentinel.sentinel_x.entity.TargetProfile;
import com.sentinel.sentinel_x.mapper.TargetProfileMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.LocalDateTime;
import java.util.List;

@Service
@RequiredArgsConstructor
public class TargetProfileServiceImpl implements TargetProfileService {

    private final TargetProfileMapper mapper;

    @Override
    public TargetProfile upsert(Long taskId, Long userId, TargetProfileDTO dto) {
        if (taskId == null || userId == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "taskId/userId 不能为空");
        }
        QueryWrapper<TargetProfile> w = new QueryWrapper<>();
        w.eq("task_id", taskId);
        TargetProfile existing = mapper.selectOne(w);

        if (existing == null) {
            TargetProfile p = new TargetProfile();
            p.setTaskId(taskId);
            p.setUserId(userId);
            apply(p, dto);
            if (p.getTargetUrl() == null || p.getTargetUrl().isBlank()) {
                throw new BusinessException(ErrorCode.PARAM_ERROR, "首次创建画像必须提供 targetUrl");
            }
            if (p.getTargetHash() == null || p.getTargetHash().isBlank()) {
                p.setTargetHash(sha256(p.getTargetUrl()));
            }
            p.setReconRounds(dto.getReconRounds() != null ? dto.getReconRounds() : 0);
            p.setVersion(0);
            p.setCreateTime(LocalDateTime.now());
            p.setUpdateTime(LocalDateTime.now());
            mapper.insert(p);
            return p;
        }

        if (!existing.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "无权修改该画像");
        }
        apply(existing, dto);
        if (dto.getReconRounds() != null) {
            existing.setReconRounds(dto.getReconRounds());
        }
        existing.setVersion(existing.getVersion() == null ? 1 : existing.getVersion() + 1);
        existing.setUpdateTime(LocalDateTime.now());
        mapper.updateById(existing);
        return existing;
    }

    @Override
    public TargetProfile getByTaskId(Long taskId, Long userId) {
        QueryWrapper<TargetProfile> w = new QueryWrapper<>();
        w.eq("task_id", taskId).eq("user_id", userId);
        return mapper.selectOne(w);
    }

    @Override
    public List<TargetProfile> listByUser(Long userId) {
        QueryWrapper<TargetProfile> w = new QueryWrapper<>();
        w.eq("user_id", userId).orderByDesc("update_time");
        return mapper.selectList(w);
    }

    private void apply(TargetProfile p, TargetProfileDTO dto) {
        if (dto.getTargetUrl() != null) p.setTargetUrl(dto.getTargetUrl());
        if (dto.getTargetHash() != null) p.setTargetHash(dto.getTargetHash());
        if (dto.getTechStack() != null) p.setTechStack(dto.getTechStack());
        if (dto.getVersions() != null) p.setVersions(dto.getVersions());
        if (dto.getEndpoints() != null) p.setEndpoints(dto.getEndpoints());
        if (dto.getAuthFlow() != null) p.setAuthFlow(dto.getAuthFlow());
        if (dto.getBusinessFlows() != null) p.setBusinessFlows(dto.getBusinessFlows());
        if (dto.getWafFingerprint() != null) p.setWafFingerprint(dto.getWafFingerprint());
        if (dto.getMiddleware() != null) p.setMiddleware(dto.getMiddleware());
        if (dto.getDataFlow() != null) p.setDataFlow(dto.getDataFlow());
        if (dto.getFindingsSummary() != null) p.setFindingsSummary(dto.getFindingsSummary());
    }

    private static String sha256(String s) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] h = md.digest(s.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder(64);
            for (byte b : h) sb.append(String.format("%02x", b));
            return sb.toString();
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "sha256 计算失败");
        }
    }
}