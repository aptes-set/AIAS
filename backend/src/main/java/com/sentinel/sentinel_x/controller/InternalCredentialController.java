package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.CredentialService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * 内部接口：凭据明文解析（P1 Step 4）。
 *
 * <p>只有 ai-platform 通过 {@code X-Internal-Token} 能调。每次解析都打一条审计日志
 * （谁、哪个用户、哪条凭据），**不记录明文**。</p>
 */
@Slf4j
@RestController
@RequestMapping("/api/internal/credentials")
@RequiredArgsConstructor
public class InternalCredentialController {

    private final CredentialService credentialService;

    /** 按 label（+ 可选 kind）解析明文——凭据经纪用（任务只有 principal 标签）。 */
    @GetMapping("/resolve-by-label")
    public Result<Map<String, Object>> resolveByLabel(
            @RequestHeader(value = "X-User-Id", required = false) Long userId,
            @RequestParam("label") String label,
            @RequestParam(value = "kind", required = false) String kind) {
        if (userId == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "X-User-Id 必填");
        }
        Map<String, Object> fields = credentialService.resolveByLabel(label, kind, userId);
        log.info("credential.resolveByLabel label={} kind={} userId={} found={}",
                label, kind, userId, fields != null);
        return Result.success(fields == null ? null : Map.of("fields", fields));
    }

    /** 解析明文。返回 {fields:{...}}；不存在返回 data=null。 */
    @GetMapping("/{id}/resolve")
    public Result<Map<String, Object>> resolve(
            @RequestHeader(value = "X-User-Id", required = false) Long userId,
            @PathVariable Long id) {
        if (userId == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "X-User-Id 必填");
        }
        Map<String, Object> fields = credentialService.resolve(id, userId);
        // 审计：只记 id 与用户，不记内容
        log.info("credential.resolve credentialId={} userId={} found={}", id, userId, fields != null);
        return Result.success(fields == null ? null : Map.of("fields", fields));
    }
}
