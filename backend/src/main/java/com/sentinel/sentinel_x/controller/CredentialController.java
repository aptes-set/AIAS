package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.CredentialDTO;
import com.sentinel.sentinel_x.entity.Credential;
import com.sentinel.sentinel_x.service.CredentialService;
import com.sentinel.sentinel_x.service.UserAccountService;
import jakarta.validation.Valid;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 凭据保险箱 API（P1 Step 4）。
 *
 * <p><b>任何响应都不含明文</b>：只回 id/label/kind/fingerprint/expiresAt。</p>
 */
@RestController
@RequestMapping("/api/credentials")
public class CredentialController {

    private final CredentialService credentialService;
    private final UserAccountService userAccountService;

    public CredentialController(CredentialService credentialService,
                                UserAccountService userAccountService) {
        this.credentialService = credentialService;
        this.userAccountService = userAccountService;
    }

    @GetMapping
    @RequirePermission("credential:list")
    public Result<List<Map<String, Object>>> list() {
        List<Map<String, Object>> rows = credentialService.listMine(currentUserId())
                .stream().map(CredentialController::toMeta).toList();
        return Result.success(rows);
    }

    @PostMapping
    @RequirePermission("credential:add")
    public Result<Map<String, Object>> create(@Valid @RequestBody CredentialDTO dto) {
        Credential saved = credentialService.create(dto, currentUserId());
        return Result.success(toMeta(saved));
    }

    @DeleteMapping("/{id}")
    @RequirePermission("credential:delete")
    public Result<Boolean> delete(@PathVariable Long id) {
        return Result.success(credentialService.delete(id, currentUserId()));
    }

    /** 只输出元数据 —— 明文永远不经过这里。 */
    static Map<String, Object> toMeta(Credential entity) {
        Map<String, Object> meta = new LinkedHashMap<>();
        meta.put("id", entity.getId());
        meta.put("label", entity.getLabel());
        meta.put("kind", entity.getKind());
        meta.put("engagementId", entity.getEngagementId());
        meta.put("fingerprint", entity.getFingerprint());
        meta.put("expiresAt", entity.getExpiresAt());
        meta.put("createTime", entity.getCreateTime());
        return meta;
    }

    private Long currentUserId() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        if (authentication == null || !authentication.isAuthenticated()) {
            throw new BusinessException(ErrorCode.TOKEN_INVALID, "未登录或token无效");
        }
        Long userId = userAccountService.getUserIdByUsername(authentication.getName());
        if (userId == null) {
            throw new BusinessException(ErrorCode.USER_NOT_FOUND, "当前用户不存在");
        }
        return userId;
    }
}
