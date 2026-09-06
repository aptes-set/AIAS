package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.ExpertAnalysisRequest;
import com.sentinel.sentinel_x.entity.ExpertAnalysis;
import com.sentinel.sentinel_x.service.ExpertAnalysisService;
import com.sentinel.sentinel_x.service.PermissionCacheService;
import com.sentinel.sentinel_x.service.UserAccountService;
import jakarta.validation.Valid;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * 人工研判记录控制器（模块二）：安全研究员人工研判的结构化沉淀。
 *
 * 鉴权：/api/expert-analysis 由 Spring Security 保护（仅登录用户）；
 * 归属：普通用户仅可见/可改自己的记录，删除放宽到管理员（管理员判定复用 system:user:manage 权限码）；
 * 限流：复用 AiRateLimitInterceptor（按用户 60 秒固定窗口，见 WebMvcConfig 注册）。
 */
@RestController
@RequestMapping("/api/expert-analysis")
public class ExpertAnalysisController {

    /** 管理员判定：拥有用户管理权限码即视为管理员（与 init.sql 权限体系一致） */
    private static final String ADMIN_PERM_CODE = "system:user:manage";

    private final ExpertAnalysisService expertAnalysisService;
    private final UserAccountService userAccountService;
    private final PermissionCacheService permissionCacheService;

    public ExpertAnalysisController(ExpertAnalysisService expertAnalysisService,
                                    UserAccountService userAccountService,
                                    PermissionCacheService permissionCacheService) {
        this.expertAnalysisService = expertAnalysisService;
        this.userAccountService = userAccountService;
        this.permissionCacheService = permissionCacheService;
    }

    /** 保存人工研判记录（落库后异步生成 AI 训练信号，见 service 层） */
    @PostMapping
    public Result<ExpertAnalysis> save(@Valid @RequestBody ExpertAnalysisRequest request) {
        return Result.success(expertAnalysisService.save(request, getCurrentUserId()));
    }

    /** 分页查询：支持 vulnType / conclusion / 时间范围 / vulnId 过滤；普通用户仅见自己的 */
    @GetMapping
    public Result<IPage<ExpertAnalysis>> list(@RequestParam(defaultValue = "1") long pageNum,
                                              @RequestParam(defaultValue = "10") long pageSize,
                                              @RequestParam(required = false) String vulnType,
                                              @RequestParam(required = false) String conclusion,
                                              @RequestParam(required = false) String beginTime,
                                              @RequestParam(required = false) String endTime,
                                              @RequestParam(required = false) Long vulnId) {
        return Result.success(expertAnalysisService.page(pageNum, pageSize, vulnType, conclusion,
                beginTime, endTime, vulnId, getCurrentUserId(), isAdmin()));
    }

    /** 详情（归属校验见 service 层） */
    @GetMapping("/{id}")
    public Result<ExpertAnalysis> detail(@PathVariable Long id) {
        return Result.success(expertAnalysisService.getById(id, getCurrentUserId(), isAdmin()));
    }

    /** 修改研判记录（仅创建者可修改，修改后自动重新生成训练信号） */
    @PutMapping("/{id}")
    public Result<ExpertAnalysis> update(@PathVariable Long id, @Valid @RequestBody ExpertAnalysisRequest request) {
        return Result.success(expertAnalysisService.update(id, request, getCurrentUserId()));
    }

    /** 删除研判记录（仅创建者或管理员） */
    @DeleteMapping("/{id}")
    public Result<String> delete(@PathVariable Long id) {
        expertAnalysisService.delete(id, getCurrentUserId(), isAdmin());
        return Result.success("删除成功");
    }

    private boolean isAdmin() {
        var perms = permissionCacheService.getPermissions(getCurrentUsername());
        return perms != null && perms.contains(ADMIN_PERM_CODE);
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
