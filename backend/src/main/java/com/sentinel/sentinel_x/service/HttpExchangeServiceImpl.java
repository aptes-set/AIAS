package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.dto.HttpExchangeDTO;
import com.sentinel.sentinel_x.entity.HttpExchange;
import com.sentinel.sentinel_x.mapper.HttpExchangeMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.LocalDateTime;

@Service
@RequiredArgsConstructor
public class HttpExchangeServiceImpl implements HttpExchangeService {

    private final HttpExchangeMapper mapper;

    @Override
    public Long save(HttpExchangeDTO dto) {
        HttpExchange e = new HttpExchange();
        e.setTaskId(dto.getTaskId());
        e.setUserId(dto.getUserId());
        e.setSessionId(dto.getSessionId());
        e.setLabel(dto.getLabel());
        e.setMethod(dto.getMethod());
        e.setUrl(dto.getUrl());
        e.setRequestHeaders(dto.getRequestHeaders());
        e.setRequestCookies(dto.getRequestCookies());
        e.setRequestBody(dto.getRequestBody());
        e.setResponseStatus(dto.getResponseStatus());
        e.setResponseHeaders(dto.getResponseHeaders());
        e.setResponseBody(dto.getResponseBody());
        e.setBodyHash(dto.getBodyHash() != null ? dto.getBodyHash() : sha256(dto.getResponseBody()));
        e.setElapsedMs(dto.getElapsedMs());
        e.setError(dto.getError());
        e.setTlsInfo(dto.getTlsInfo());
        e.setArtifactPath(dto.getArtifactPath());
        e.setConsoleLog(dto.getConsoleLog());
        e.setTags(dto.getTags() == null ? null : String.join(",", dto.getTags()));
        e.setSource(dto.getSource() != null ? dto.getSource() : "engine");
        e.setBodyTruncated(dto.getBodyTruncated() != null ? dto.getBodyTruncated() : 0);
        e.setBodyOmitted(dto.getBodyOmitted() != null ? dto.getBodyOmitted() : 0);
        e.setCreateTime(LocalDateTime.now());
        mapper.insert(e);
        return e.getId();
    }

    @Override
    public HttpExchange getById(Long id) {
        return mapper.selectById(id);
    }

    @Override
    public IPage<HttpExchange> pageByUser(Long userId, Long taskId, String sessionId,
                                           String label, int pageNum, int pageSize) {
        Page<HttpExchange> page = new Page<>(pageNum, pageSize);
        QueryWrapper<HttpExchange> w = new QueryWrapper<>();
        w.eq("user_id", userId);
        if (taskId != null) w.eq("task_id", taskId);
        if (sessionId != null && !sessionId.isBlank()) w.eq("session_id", sessionId);
        if (label != null && !label.isBlank()) w.like("label", label);
        w.orderByDesc("create_time");
        return mapper.selectPage(page, w);
    }

    private String sha256(String s) {
        if (s == null) return null;
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] h = md.digest(s.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder("sha256:");
            for (byte b : h) sb.append(String.format("%02x", b));
            return sb.toString();
        } catch (Exception e) {
            return null;
        }
    }
}