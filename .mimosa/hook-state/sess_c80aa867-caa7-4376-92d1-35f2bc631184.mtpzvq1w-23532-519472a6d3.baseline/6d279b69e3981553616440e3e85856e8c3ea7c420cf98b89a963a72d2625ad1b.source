package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.PermissionDTO;
import com.sentinel.sentinel_x.entity.Permission;
import com.sentinel.sentinel_x.service.PermissionService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/admin/permissions")
public class AdminPermissionController {

    private final PermissionService permissionService;

    public AdminPermissionController(PermissionService permissionService) {
        this.permissionService = permissionService;
    }

    @GetMapping
    @RequirePermission("permission:list")
    public Result<IPage<Permission>> list(@RequestParam(defaultValue = "1") Integer pageNum,
                                          @RequestParam(defaultValue = "10") Integer pageSize) {
        return Result.success(permissionService.getPermissionPage(pageNum, pageSize));
    }

    @PostMapping
    @RequirePermission("permission:add")
    public Result<String> add(@Valid @RequestBody PermissionDTO dto) {
        permissionService.addPermission(dto);
        return Result.success("新增成功");
    }

    @PutMapping
    @RequirePermission("permission:update")
    public Result<String> update(@Valid @RequestBody PermissionDTO dto) {
        permissionService.updatePermission(dto);
        return Result.success("修改成功");
    }

    @DeleteMapping("/{id}")
    @RequirePermission("permission:delete")
    public Result<String> delete(@PathVariable Long id) {
        permissionService.deletePermission(id);
        return Result.success("删除成功");
    }
}