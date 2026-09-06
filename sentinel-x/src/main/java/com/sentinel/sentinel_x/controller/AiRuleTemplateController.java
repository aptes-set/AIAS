package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.AiRuleTemplateRequest;
import com.sentinel.sentinel_x.entity.AiRuleTemplate;
import com.sentinel.sentinel_x.service.AiRuleTemplateService;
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

import java.util.Map;

/**
 * AI 规则模板控制器（模块九闭环）：生成规则草案的持久化、查询、启用与引擎同步标记。
 *
 * 鉴权：/api/ai/** 由 Spring Security 保护（仅登录用户）；
 * 归属：非管理员仅可查看/操作自己创建的模板（管理员判定复用 system:user:manage 权限码）。
 */
@RestController
@RequestMapping("/api/ai/rule-templates")
public class AiRuleTemplateController {

    /** 管理员判定：拥有用户管理权限码即视为管理员（与 init.sql 权限体系一致） */
    private static final String ADMIN_PERM_CODE = "system:user:manage";
    private static final String SYNC_PERM_CODE = "system:user:manage";

    private final AiRuleTemplateService templateService;
    private final UserAccountService userAccountService;
    private final PermissionCacheService permissionCacheService;

    public AiRuleTemplateController(AiRuleTemplateService templateService,
                                    UserAccountService userAccountService,
                                    PermissionCacheService permissionCacheService) {
        this.templateService = templateService;
        this.userAccountService = userAccountService;
        this.permissionCacheService = permissionCacheService;
    }

    /** 保存规则模板（AI 生成草案确认入库，或人工录入） */
    @PostMapping
    public Result<AiRuleTemplate> save(@Valid @RequestBody AiRuleTemplateRequest request) {
        AiRuleTemplate template = new AiRuleTemplate();
        template.setRuleName(request.getRuleName());
        template.setRuleType(request.getRuleType());
        template.setRuleContent(request.getRuleContent());
        template.setExplanation(request.getExplanation());
        template.setTargetType(request.getTargetType());
        template.setCreatedBy(getCurrentUserId());
        return Result.success(templateService.save(template));
    }

    /** 分页查询：status（draft/enabled/disabled）与 keyword（规则名模糊）可选 */
    @GetMapping
    public Result<IPage<AiRuleTemplate>> list(@RequestParam(defaultValue = "1") long pageNum,
                                              @RequestParam(defaultValue = "10") long pageSize,
                                              @RequestParam(required = false) String status,
                                              @RequestParam(required = false) String keyword) {
        boolean isAdmin = isAdmin();
        return Result.success(templateService.page(pageNum, pageSize, status, keyword, getCurrentUserId(), isAdmin));
    }

    /** 启用/停用：body {"status": "enabled"|"disabled"|"draft"} */
    @PutMapping("/{id}/status")
    public Result<AiRuleTemplate> updateStatus(@PathVariable Long id, @RequestBody Map<String, String> body) {
        String status = body.get("status");
        if (!AiRuleTemplate.STATUS_ENABLED.equals(status) && !AiRuleTemplate.STATUS_DISABLED.equals(status)
                && !AiRuleTemplate.STATUS_DRAFT.equals(status)) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "status 必须为 draft/enabled/disabled");
        }
        return Result.success(templateService.updateStatus(id, status, getCurrentUserId(), isAdmin()));
    }

    /** 同步到扫描引擎：置 enabled + 刷新 sync_time（引擎按 status/sync_time 增量拉取） */
    @PostMapping("/{id}/sync")
    public Result<AiRuleTemplate> sync(@PathVariable Long id) {
        return Result.success(templateService.syncToEngine(id, getCurrentUserId(), isAdmin()));
    }

    /** 删除模板 */
    @DeleteMapping("/{id}")
    public Result<String> delete(@PathVariable Long id) {
        templateService.delete(id, getCurrentUserId(), isAdmin());
        return Result.success("删除成功");
    }

    private boolean isAdmin() {
        var perms = permissionCacheService.getPermissions(getCurrentUsername());
        return perms != null && perms.contains(ADMIN_PERM_CODE);
    }

    private String getCurrentUsername() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        return authentication.getName();
    }

    private Long getCurrentUserId() {
        return userAccountService.getUserIdByUsername(getCurrentUsername());
    }
}
