package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.AssetGroupDTO;
import com.sentinel.sentinel_x.service.AssetGroupService;
import com.sentinel.sentinel_x.service.UserAccountService;
import jakarta.validation.Valid;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * 资产分组管理：分组 CRUD + 组内资产数量统计。
 * 权限复用资产模块的权限点，无需新增权限数据。
 */
@RestController
@RequestMapping("/api/asset-groups")
public class AssetGroupController {

    private final AssetGroupService assetGroupService;
    private final UserAccountService userAccountService;

    public AssetGroupController(AssetGroupService assetGroupService, UserAccountService userAccountService) {
        this.assetGroupService = assetGroupService;
        this.userAccountService = userAccountService;
    }

    @GetMapping
    @RequirePermission("asset:list")
    public Result<List<Map<String, Object>>> list() {
        return Result.success(assetGroupService.listGroups(getCurrentUserId()));
    }

    @PostMapping
    @RequirePermission("asset:add")
    public Result<String> add(@Valid @RequestBody AssetGroupDTO dto) {
        assetGroupService.addGroup(dto, getCurrentUserId());
        return Result.success("新增成功");
    }

    @PutMapping
    @RequirePermission("asset:edit")
    public Result<String> update(@Valid @RequestBody AssetGroupDTO dto) {
        assetGroupService.updateGroup(dto, getCurrentUserId());
        return Result.success("修改成功");
    }

    @DeleteMapping("/{id}")
    @RequirePermission("asset:delete")
    public Result<Integer> delete(@PathVariable Long id) {
        int moved = assetGroupService.deleteGroup(id, getCurrentUserId());
        return Result.success(moved);
    }

    private Long getCurrentUserId() {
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
