package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.AiSessionDTO;
import com.sentinel.sentinel_x.entity.AiSession;
import com.sentinel.sentinel_x.mapper.AiSessionMapper;
import com.sentinel.sentinel_x.util.ApiKeyEncryptor;
import lombok.RequiredArgsConstructor;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;

import java.time.LocalDateTime;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

@Service
@RequiredArgsConstructor
public class AiSessionServiceImpl implements AiSessionService {

    private static final ObjectMapper M = new ObjectMapper();
    private final AiSessionMapper mapper;
    private final ApiKeyEncryptor encryptor;

    @Override
    public AiSession create(AiSessionDTO dto, Long userId) {
        AiSession s = new AiSession();
        s.setUserId(userId);
        s.setSessionId(dto.getSessionId());
        s.setLabel(dto.getLabel());
        s.setRoleTag(dto.getRoleTag());
        s.setEncryptedData(encryptor.encrypt(buildPlain(dto)));
        s.setStatus("active");
        s.setCreateTime(LocalDateTime.now());
        s.setUpdateTime(LocalDateTime.now());
        try {
            mapper.insert(s);
        } catch (DuplicateKeyException e) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "会话已存在：" + dto.getSessionId());
        }
        return s;
    }

    @Override
    public AiSession update(String sessionId, Long userId, AiSessionDTO dto) {
        AiSession s = getBySessionId(sessionId, userId);
        if (s == null) throw new BusinessException(ErrorCode.USER_NOT_FOUND, "会话不存在");
        s.setLabel(dto.getLabel());
        s.setRoleTag(dto.getRoleTag());
        s.setEncryptedData(encryptor.encrypt(buildPlain(dto)));
        s.setUpdateTime(LocalDateTime.now());
        mapper.updateById(s);
        return s;
    }

    @Override
    public AiSession getBySessionId(String sessionId, Long userId) {
        QueryWrapper<AiSession> w = new QueryWrapper<>();
        w.eq("user_id", userId).eq("session_id", sessionId);
        return mapper.selectOne(w);
    }

    @Override
    public List<AiSession> listByUser(Long userId) {
        QueryWrapper<AiSession> w = new QueryWrapper<>();
        w.eq("user_id", userId).orderByDesc("update_time");
        return mapper.selectList(w);
    }

    @Override
    public void delete(String sessionId, Long userId) {
        AiSession s = getBySessionId(sessionId, userId);
        if (s == null) return;
        mapper.deleteById(s.getId());
    }

    @Override
    public AiSession verify(String sessionId, Long userId) {
        AiSession s = getBySessionId(sessionId, userId);
        if (s == null) return null;
        if (s.getExpiresAt() != null && s.getExpiresAt().isBefore(LocalDateTime.now())) {
            s.setStatus("expired");
            mapper.updateById(s);
        }
        return s;
    }

    @Override
    public Map<String, Object> getDecryptedForCall(String sessionId, Long userId) {
        AiSession s = getBySessionId(sessionId, userId);
        if (s == null) return null;
        try {
            return M.readValue(encryptor.decrypt(s.getEncryptedData()), Map.class);
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "会话解密失败");
        }
    }

    private String buildPlain(AiSessionDTO dto) {
        Map<String, Object> m = new HashMap<>();
        m.put("username", dto.getUsername());
        m.put("password", dto.getPassword());
        m.put("loginUrl", dto.getLoginUrl());
        m.put("loginPayload", dto.getLoginPayload());
        m.put("cookies", dto.getCookies());
        m.put("headers", dto.getHeaders());
        m.put("autoLogin", dto.getAutoLogin());
        try {
            return M.writeValueAsString(m);
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "会话序列化失败");
        }
    }
}
