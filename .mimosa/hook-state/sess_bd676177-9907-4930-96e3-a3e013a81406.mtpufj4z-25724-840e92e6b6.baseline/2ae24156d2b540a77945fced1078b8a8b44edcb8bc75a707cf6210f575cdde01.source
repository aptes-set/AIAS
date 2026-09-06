package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.AssetBatchGroupDTO;
import com.sentinel.sentinel_x.dto.AssetDTO;
import com.sentinel.sentinel_x.dto.AssetImportDTO;
import com.sentinel.sentinel_x.dto.AssetQueryDTO;
import com.sentinel.sentinel_x.entity.Asset;
import com.sentinel.sentinel_x.service.AssetService;
import com.sentinel.sentinel_x.service.UserAccountService;
import jakarta.validation.Valid;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api/assets")
public class AssetController {

    private final AssetService assetService;
    private final UserAccountService userAccountService;

    public AssetController(AssetService assetService, UserAccountService userAccountService) {
        this.assetService = assetService;
        this.userAccountService = userAccountService;
    }

    @GetMapping
    @RequirePermission("asset:list")
    public Result<IPage<Asset>> list(AssetQueryDTO dto) {
        Long userId = getCurrentUserId();
        return Result.success(assetService.getAssetPage(dto, userId));
    }

    @PostMapping
    @RequirePermission("asset:add")
    public Result<String> add(@Valid @RequestBody AssetDTO dto) {
        Long userId = getCurrentUserId();
        assetService.addAsset(dto, userId);
        return Result.success("新增成功");
    }

    @PutMapping
    @RequirePermission("asset:edit")
    public Result<String> update(@Valid @RequestBody AssetDTO dto) {
        Long userId = getCurrentUserId();
        assetService.updateAsset(dto, userId);
        return Result.success("修改成功");
    }

    @DeleteMapping("/{id}")
    @RequirePermission("asset:delete")
    public Result<String> delete(@PathVariable Long id) {
        Long userId = getCurrentUserId();
        assetService.deleteAsset(id, userId);
        return Result.success("删除成功");
    }

    @DeleteMapping("/batch")
    @RequirePermission("asset:delete")
    public Result<Integer> deleteBatch(@RequestBody List<Long> ids) {
        Long userId = getCurrentUserId();
        int deleted = assetService.deleteAssets(ids, userId);
        return Result.success(deleted);
    }

    /**
     * 批量修改资产分组：{ assetIds: [..], groupId: 1 }（groupId 为 null 表示移出分组）
     */
    @PutMapping("/batch-group")
    @RequirePermission("asset:edit")
    public Result<Integer> batchGroup(@RequestBody AssetBatchGroupDTO dto) {
        if (dto == null || dto.getAssetIds() == null || dto.getAssetIds().isEmpty()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "assetIds 不能为空");
        }
        Long userId = getCurrentUserId();
        int updated = assetService.batchUpdateGroup(dto.getAssetIds(), dto.getGroupId(), userId);
        return Result.success(updated);
    }

    @PostMapping("/import")
    public Result<Integer> importAssets(@Valid @RequestBody AssetImportDTO dto) {
        Long userId = getCurrentUserId();
        int imported = assetService.importAssets(dto, userId);
        return Result.success(imported);
    }

    private Long getCurrentUserId() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        if (authentication == null || !authentication.isAuthenticated()) {
            throw new BusinessException(ErrorCode.TOKEN_INVALID, "未登录或token无效");
        }
        String username = authentication.getName();
        Long userId = userAccountService.getUserIdByUsername(username);
        if (userId == null) {
            throw new BusinessException(ErrorCode.USER_NOT_FOUND, "当前用户不存在");
        }
        return userId;
    }
}