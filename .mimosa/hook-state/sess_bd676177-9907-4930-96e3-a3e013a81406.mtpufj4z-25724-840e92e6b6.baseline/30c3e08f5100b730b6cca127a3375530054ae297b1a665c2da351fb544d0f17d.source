package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.PermissionCacheService;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/admin/cache")
public class AdminCacheController {

    private final PermissionCacheService permissionCacheService;

    public AdminCacheController(PermissionCacheService permissionCacheService) {
        this.permissionCacheService = permissionCacheService;
    }

    @PostMapping("/refresh")
    @RequirePermission("cache:refresh")
    public Result<String> refresh() {
        permissionCacheService.clearAllCache();
        return Result.success("权限缓存已刷新");
    }
}