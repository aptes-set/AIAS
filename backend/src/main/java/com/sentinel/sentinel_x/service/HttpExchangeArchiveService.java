package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.UpdateWrapper;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.entity.HttpExchange;
import com.sentinel.sentinel_x.entity.HttpExchangeArchive;
import com.sentinel.sentinel_x.mapper.HttpExchangeArchiveMapper;
import com.sentinel.sentinel_x.mapper.HttpExchangeMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.LocalDateTime;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.zip.Deflater;
import java.util.zip.Inflater;

@Service
@RequiredArgsConstructor
@Slf4j
public class HttpExchangeArchiveService {

    private static final int BATCH_LIMIT = 500;

    private final HttpExchangeMapper httpExchangeMapper;
    private final HttpExchangeArchiveMapper archiveMapper;
    private final ObjectMapper objectMapper;

    @Transactional(rollbackFor = Exception.class)
    public Map<String, Object> archiveOlderThan(int days) {
        LocalDateTime threshold = LocalDateTime.now().minusDays(Math.max(1, days));
        QueryWrapper<HttpExchange> w = new QueryWrapper<>();
        w.lt("create_time", threshold);
        w.and(q -> q.isNotNull("request_body").or().isNotNull("response_body"));
        w.orderByAsc("id");
        w.last("LIMIT " + BATCH_LIMIT);

        List<HttpExchange> rows = httpExchangeMapper.selectList(w);
        int archived = 0, errors = 0;
        for (HttpExchange h : rows) {
            try {
                archiveOne(h);
                archived++;
            } catch (Exception e) {
                log.error("归档 http_exchange id={} 失败", h.getId(), e);
                errors++;
            }
        }
        Map<String, Object> r = new HashMap<>();
        r.put("scanned", rows.size());
        r.put("archived", archived);
        r.put("errors", errors);
        r.put("threshold", threshold.toString());
        return r;
    }

    private void archiveOne(HttpExchange h) throws Exception {
        Map<String, Object> bundle = new LinkedHashMap<>();
        bundle.put("request_body", h.getRequestBody());
        bundle.put("response_body", h.getResponseBody());
        bundle.put("body_hash", h.getBodyHash());
        byte[] raw = objectMapper.writeValueAsBytes(bundle);
        byte[] compressed = deflate(raw);
        String sha = sha256Hex(raw);

        HttpExchangeArchive a = new HttpExchangeArchive();
        a.setOrigId(h.getId());
        a.setTaskId(h.getTaskId());
        a.setBodySha256(sha);
        a.setPayload(compressed);
        a.setArchivedAt(LocalDateTime.now());
        archiveMapper.insert(a);

        UpdateWrapper<HttpExchange> u = new UpdateWrapper<>();
        u.eq("id", h.getId())
         .set("request_body", null)
         .set("response_body", null)
         .set("console_log", null)
         .set("tls_info", null);
        httpExchangeMapper.update(null, u);
    }

    public Map<String, Object> restore(Long origId) throws Exception {
        QueryWrapper<HttpExchangeArchive> w = new QueryWrapper<>();
        w.eq("orig_id", origId).orderByDesc("archived_at").last("LIMIT 1");
        HttpExchangeArchive a = archiveMapper.selectOne(w);
        if (a == null) return null;
        byte[] raw = inflate(a.getPayload());
        Map<String, Object> bundle = objectMapper.readValue(raw, Map.class);
        bundle.put("body_sha256", a.getBodySha256());
        bundle.put("archived_at", a.getArchivedAt().toString());
        bundle.put("orig_id", a.getOrigId());
        return bundle;
    }

    private static byte[] deflate(byte[] data) {
        Deflater d = new Deflater(Deflater.BEST_SPEED);
        d.setInput(data);
        d.finish();
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        while (!d.finished()) {
            int n = d.deflate(buf);
            if (n > 0) out.write(buf, 0, n);
        }
        d.end();
        return out.toByteArray();
    }

    private static byte[] inflate(byte[] data) throws Exception {
        Inflater i = new Inflater();
        i.setInput(data);
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        while (!i.finished()) {
            int n = i.inflate(buf);
            if (n == 0 && i.needsInput()) break;
            out.write(buf, 0, n);
        }
        i.end();
        return out.toByteArray();
    }

    private static String sha256Hex(byte[] data) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] h = md.digest(data);
            StringBuilder sb = new StringBuilder(64);
            for (byte b : h) sb.append(String.format("%02x", b));
            return sb.toString();
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }
}