package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.EngagementDTO;
import com.sentinel.sentinel_x.entity.Engagement;
import com.sentinel.sentinel_x.service.EngagementService;
import com.sentinel.sentinel_x.service.UserAccountService;
import jakarta.validation.Valid;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.List;

/**
 * 交战（授权边界）API（P1）。
 *
 * <p>前端只需一个名称就能建交战；其余字段（ROE/范围/窗口）都可以后补，
 * 避免一上来就堆参数表单（规格书 §2.1）。</p>
 */
@RestController
@RequestMapping("/api/engagements")
public class EngagementController {

    private final EngagementService engagementService;
    private final UserAccountService userAccountService;

    public EngagementController(EngagementService engagementService,
                                UserAccountService userAccountService) {
        this.engagementService = engagementService;
        this.userAccountService = userAccountService;
    }

    @GetMapping
    @RequirePermission("engagement:list")
    public Result<IPage<Engagement>> page(@RequestParam(defaultValue = "1") int pageNum,
                                          @RequestParam(defaultValue = "10") int pageSize,
                                          @RequestParam(required = false) String status) {
        return Result.success(engagementService.page(currentUserId(), pageNum, pageSize, status));
    }

    @GetMapping("/mine")
    @RequirePermission("engagement:list")
    public Result<List<Engagement>> mine() {
        return Result.success(engagementService.listMine(currentUserId()));
    }

    @GetMapping("/{id}")
    @RequirePermission("engagement:list")
    public Result<Engagement> get(@PathVariable Long id) {
        return Result.success(engagementService.get(id, currentUserId()));
    }

    @PostMapping
    @RequirePermission("engagement:add")
    public Result<Engagement> create(@Valid @RequestBody EngagementDTO dto) {
        return Result.success(engagementService.create(dto, currentUserId()));
    }

    @PutMapping
    @RequirePermission("engagement:edit")
    public Result<Engagement> update(@Valid @RequestBody EngagementDTO dto) {
        return Result.success(engagementService.update(dto, currentUserId()));
    }

    /** 关闭交战：closed 之后只读 */
    @PostMapping("/{id}/close")
    @RequirePermission("engagement:close")
    public Result<Engagement> close(@PathVariable Long id) {
        return Result.success(engagementService.close(id, currentUserId()));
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
