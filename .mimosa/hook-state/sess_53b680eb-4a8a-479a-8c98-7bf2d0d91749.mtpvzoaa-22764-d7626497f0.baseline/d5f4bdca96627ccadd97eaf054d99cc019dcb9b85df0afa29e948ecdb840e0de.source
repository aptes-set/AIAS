package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.KnowledgeContributionRequest;
import com.sentinel.sentinel_x.entity.KnowledgeContribution;
import com.sentinel.sentinel_x.service.KnowledgeContributionService;
import com.sentinel.sentinel_x.service.PermissionCacheService;
import com.sentinel.sentinel_x.service.UserAccountService;
import jakarta.validation.Valid;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * 知识贡献案例控制器（模块五）。
 *
 * 鉴权：/api/knowledge-contributions 由 Spring Security 保护（仅登录用户）；
 * 权限：提交/查看我的贡献为登录用户；待审核列表与审核动作为管理员
 * （判定复用 system:user:manage 权限码）；
 * 脱敏：提交时服务端强制本地脱敏（Anonymizer），客户端无法绕过；
 * 限流：复用 AiRateLimitInterceptor（见 WebMvcConfig 注册）。
 */
@RestController
@RequestMapping("/api/knowledge-contributions")
public class KnowledgeContributionController {

    private static final String ADMIN_PERM_CODE = "system:user:manage";

    private final KnowledgeContributionService contributionService;
    private final UserAccountService userAccountService;
    private final PermissionCacheService permissionCacheService;

    public KnowledgeContributionController(KnowledgeContributionService contributionService,
                                           UserAccountService userAccountService,
                                           PermissionCacheService permissionCacheService) {
        this.contributionService = contributionService;
        this.userAccountService = userAccountService;
        this.permissionCacheService = permissionCacheService;
    }

    /** 提交案例（自动脱敏 → 质量预检 → 待审核） */
    @PostMapping
    public Result<KnowledgeContribution> submit(@Valid @RequestBody KnowledgeContributionRequest request) {
        return Result.success(contributionService.submit(request, getCurrentUserId()));
    }

    /** 查看我的贡献（分页） */
    @GetMapping
    public Result<IPage<KnowledgeContribution>> mine(@RequestParam(defaultValue = "1") long pageNum,
                                                     @RequestParam(defaultValue = "10") long pageSize) {
        return Result.success(contributionService.pageMine(pageNum, pageSize, getCurrentUserId()));
    }

    /** 管理员查看待审核（分页） */
    @GetMapping("/pending")
    public Result<IPage<KnowledgeContribution>> pending(@RequestParam(defaultValue = "1") long pageNum,
                                                        @RequestParam(defaultValue = "10") long pageSize) {
        requireAdmin();
        return Result.success(contributionService.pagePending(pageNum, pageSize));
    }

    /** 管理员审核通过（通过后异步上传 AI 中台入库 Qdrant） */
    @PutMapping("/{id}/approve")
    public Result<KnowledgeContribution> approve(@PathVariable Long id) {
        requireAdmin();
        return Result.success(contributionService.approve(id, getCurrentUserId()));
    }

    /** 管理员审核拒绝（body 可选：{"reason": "..."}） */
    @PutMapping("/{id}/reject")
    public Result<String> reject(@PathVariable Long id, @RequestBody(required = false) Map<String, String> body) {
        requireAdmin();
        contributionService.reject(id, body == null ? null : body.get("reason"), getCurrentUserId());
        return Result.success("已拒绝");
    }

    private void requireAdmin() {
        var perms = permissionCacheService.getPermissions(getCurrentUsername());
        if (perms == null || !perms.contains(ADMIN_PERM_CODE)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "仅管理员可执行该操作");
        }
    }

    private String getCurrentUsername() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        if (authentication == null || !authentication.isAuthenticated()) {
            throw new BusinessException(ErrorCode.TOKEN_INVALID, "登录状态已失效");
        }
        return authentication.getName();
    }

    private Long getCurrentUserId() {
        Long userId = userAccountService.getUserIdByUsername(getCurrentUsername());
        if (userId == null) {
            throw new BusinessException(ErrorCode.USER_NOT_FOUND, "用户不存在");
        }
        return userId;
    }
}
