package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.entity.AttackExperience;
import com.sentinel.sentinel_x.mapper.AttackExperienceMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.List;
import java.util.Map;

/**
 * 攻击经验库（CP-3.7）：按 pattern_id / 技术指纹沉淀可复用经验。
 */
@Service
@RequiredArgsConstructor
public class AttackExperienceService {

    private final AttackExperienceMapper mapper;

    public AttackExperience record(Map<String, Object> body, Long userId) {
        String patternId = str(body.get("attackPatternId"));
        if (patternId == null || patternId.isBlank()) {
            throw new BusinessException(400, "attackPatternId 必填");
        }
        String result = str(body.get("result"));
        if (!"success".equals(result) && !"failed".equals(result) && !"partial".equals(result)) {
            throw new BusinessException(400, "result 必须是 success|failed|partial");
        }

        AttackExperience e = new AttackExperience();
        e.setAttackPatternId(patternId);
        String targetHash = str(body.get("targetHash"));
        // target_hash NOT NULL：未提供时用稳定占位哈希（同一 pattern 的经验仍可召回）
        e.setTargetHash((targetHash == null || targetHash.isBlank()) ? sha256("unknown-target") : targetHash);
        e.setTechFingerprint(str(body.get("techFingerprint")));
        e.setTechStackSnapshot(body.get("techStackSnapshot"));
        e.setAttemptPlan(body.get("attemptPlan"));
        e.setResult(result);
        e.setEffectivePayloads(body.get("effectivePayloads"));
        e.setFailureReason(truncate(str(body.get("failureReason")), 512));
        e.setElapsedMs(toInt(body.get("elapsedMs")));
        Integer tokens = toInt(body.get("tokenSpent"));
        e.setTokenSpent(tokens == null ? 0 : tokens);
        mapper.insert(e);
        return e;
    }

    public List<AttackExperience> recall(String patternId, String techFingerprint, int limit) {
        if (patternId == null || patternId.isBlank()) {
            throw new BusinessException(400, "patternId 必填");
        }
        return query(patternId, techFingerprint, Math.max(1, Math.min(limit, 50)));
    }

    /** 效果评分：同一 pattern（+指纹）的成功/部分/失败率与成本。 */
    public Map<String, Object> score(String patternId, String techFingerprint) {
        if (patternId == null || patternId.isBlank()) {
            throw new BusinessException(400, "patternId 必填");
        }
        List<AttackExperience> rows = query(patternId, techFingerprint, 200);
        int success = 0, partial = 0, failed = 0;
        long elapsed = 0, tokens = 0;
        for (AttackExperience row : rows) {
            if ("success".equals(row.getResult())) success++;
            else if ("partial".equals(row.getResult())) partial++;
            else failed++;
            if (row.getElapsedMs() != null) elapsed += row.getElapsedMs();
            if (row.getTokenSpent() != null) tokens += row.getTokenSpent();
        }
        int total = rows.size();
        double rate = total == 0 ? 0.0 : (success + 0.5 * partial) / total;
        Map<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("patternId", patternId);
        out.put("techFingerprint", techFingerprint == null ? "" : techFingerprint);
        out.put("total", total);
        out.put("success", success);
        out.put("partial", partial);
        out.put("failed", failed);
        out.put("effectiveness", Math.round(rate * 1000d) / 1000d);
        out.put("avgElapsedMs", total == 0 ? 0 : elapsed / total);
        out.put("avgTokens", total == 0 ? 0 : tokens / total);
        return out;
    }

    private List<AttackExperience> query(String patternId, String techFingerprint, int n) {
        LambdaQueryWrapper<AttackExperience> q = new LambdaQueryWrapper<>();
        q.eq(AttackExperience::getAttackPatternId, patternId);
        if (techFingerprint != null && !techFingerprint.isBlank()) {
            q.eq(AttackExperience::getTechFingerprint, techFingerprint);
        }
        q.orderByDesc(AttackExperience::getCreateTime).last("LIMIT " + n);
        List<AttackExperience> rows = new java.util.ArrayList<>(mapper.selectList(q));
        // 效果优先：success > partial > failed；同结果按时间新→旧（P6 召回排序）
        rows.sort((a, b) -> {
            int byResult = Integer.compare(resultRank(b), resultRank(a));
            if (byResult != 0) return byResult;
            if (a.getCreateTime() == null) return 1;
            if (b.getCreateTime() == null) return -1;
            return b.getCreateTime().compareTo(a.getCreateTime());
        });
        return rows;
    }

    private static int resultRank(AttackExperience row) {
        if ("success".equals(row.getResult())) return 3;
        if ("partial".equals(row.getResult())) return 2;
        return 1;
    }

    private static String str(Object v) {
        return v == null ? null : String.valueOf(v);
    }

    private static String truncate(String s, int max) {
        if (s == null) return null;
        return s.length() <= max ? s : s.substring(0, max);
    }

    private static Integer toInt(Object v) {
        if (v == null) return null;
        try {
            return Integer.parseInt(String.valueOf(v));
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static String sha256(String s) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] digest = md.digest(s.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder(64);
            for (byte b : digest) {
                sb.append(String.format("%02x", b));
            }
            return sb.toString();
        } catch (Exception e) {
            return "0".repeat(64);
        }
    }
}
