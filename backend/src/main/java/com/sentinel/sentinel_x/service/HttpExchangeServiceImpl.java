package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.dto.HttpExchangeDTO;
import com.sentinel.sentinel_x.entity.HttpExchange;
import com.sentinel.sentinel_x.mapper.HttpExchangeMapper;
import lombok.RequiredArgsConstructor;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.LocalDateTime;

/**
 * 证据链主表读写。
 *
 * <p>Phase 5.4（2026-12-11 B5）：迁移到 {@code http_exchange_v2} 的两个开关都在这里，
 * 用环境变量直读（{@code HTTP_EXCHANGE_DUAL_WRITE} / {@code HTTP_EXCHANGE_READ_V2}），
 * 默认全关 = 产品默认行为不变：</p>
 *
 * <ul>
 *   <li>双写开：{@code save()} 写完 v1 再把同一行写进 v2。v2 写失败<b>不回滚</b> v1 且
 *       只记 warning —— 主表仍是 v1，双写是"旁路观察"，不能因为它把证据写丢。</li>
 *   <li>读切 v2：{@code getById} / {@code pageByUser} 走 v2；v2 查不到时回落 v1，
 *       保证迁移窗口内不会出现"证据突然查不到"。</li>
 * </ul>
 */
@Service
@RequiredArgsConstructor
public class HttpExchangeServiceImpl implements HttpExchangeService {

    private static final Logger log = LoggerFactory.getLogger(HttpExchangeServiceImpl.class);

    private final HttpExchangeMapper mapper;

    @Value("${HTTP_EXCHANGE_WRITE_TARGET:v1}")
    private String writeTarget;

    @Value("${HTTP_EXCHANGE_DUAL_WRITE:0}")
    private String dualWriteFlag;

    @Value("${HTTP_EXCHANGE_READ_V2:0}")
    private String readV2Flag;

    /**
     * 写目标：v1（默认）/ both（迁移窗口双写）/ v2（切读之后，旧表已只读）。
     *
     * `HTTP_EXCHANGE_DUAL_WRITE=1` 等价于 both（历史兼容）：上一轮只声明了双写开关，
     * 切读之后还需要"只写 v2"，否则旧表置只读的那一刻产品就写不动了。
     */
    String writeMode() {
        String mode = (writeTarget == null ? "" : writeTarget.trim().toLowerCase());
        if ("v2".equals(mode) || "both".equals(mode) || "v1".equals(mode)) return mode;
        return dualWrite() ? "both" : "v1";
    }

    boolean dualWrite() {
        return enabled(dualWriteFlag) || "both".equals(
                writeTarget == null ? "" : writeTarget.trim().toLowerCase());
    }

    boolean readV2() {
        return enabled(readV2Flag);
    }

    private static boolean enabled(String raw) {
        if (raw == null) return false;
        String v = raw.trim().toLowerCase();
        return "1".equals(v) || "true".equals(v) || "on".equals(v) || "yes".equals(v);
    }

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
        // 写目标由 writeMode() 决定：v1（默认）/ both（迁移窗口）/ v2（切读之后，旧表已只读）。
        String mode = writeMode();
        if ("v2".equals(mode)) {
            // 只写 v2：此时旧表已 REVOKE 掉写权限，写 v1 会直接报错。
            // v2 插入失败必须抛出去 —— 这是唯一写目标，吞掉就等于丢证据。
            mapper.insertV2(e);
            return e.getId();
        }
        mapper.insert(e);
        if ("both".equals(mode)) {
            // 沿用 v1 的 id（见 mapper 注释）：v2 与 v1 逐行对齐，读切之后同一个 id 指向同一行。
            // 双写是旁路观察：v2 失败不影响本次写入结果，但必须留 warning。
            try {
                mapper.insertV2WithId(e);
            } catch (RuntimeException ex) {
                log.warn("http_exchange dual-write to v2 failed (v1 kept): {}", ex.toString());
            }
        }
        return e.getId();
    }

    @Override
    public HttpExchange getById(Long id) {
        if (readV2()) {
            HttpExchange v2 = mapper.selectV2ById(id);
            if (v2 != null) return v2;
            log.debug("http_exchange_v2 miss for id={}, falling back to v1", id);
        }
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
        if (readV2()) {
            try {
                IPage<HttpExchange> v2 = mapper.selectV2Page(page, w);
                // v2 有数据就用 v2；v2 还是空的（迁移刚开始）就回落 v1，绝不返回"空列表冒充没有证据"。
                if (v2 != null && v2.getTotal() > 0) return v2;
            } catch (RuntimeException ex) {
                log.warn("http_exchange_v2 page failed, falling back to v1: {}", ex.toString());
            }
        }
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