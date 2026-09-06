package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.AssignPermissionDTO;
import com.sentinel.sentinel_x.dto.AssignUserDTO;
import com.sentinel.sentinel_x.dto.RoleDTO;
import com.sentinel.sentinel_x.entity.Role;
import com.sentinel.sentinel_x.service.RoleService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api/admin/roles")
public class AdminRoleController {

    private final RoleService roleService;

    public AdminRoleController(RoleService roleService) {
        this.roleService = roleService;
    }

    @GetMapping
    @RequirePermission("role:list")
    public Result<IPage<Role>> list(@RequestParam(defaultValue = "1") Integer pageNum,
                                    @RequestParam(defaultValue = "10") Integer pageSize) {
        return Result.success(roleService.getRolePage(pageNum, pageSize));
    }

    @PostMapping
    @RequirePermission("role:add")
    public Result<String> add(@Valid @RequestBody RoleDTO dto) {
        roleService.addRole(dto);
        return Result.success("新增成功");
    }

    @PutMapping
    @RequirePermission("role:update")
    public Result<String> update(@Valid @RequestBody RoleDTO dto) {
        roleService.updateRole(dto);
        return Result.success("修改成功");
    }

    @DeleteMapping("/{id}")
    @RequirePermission("role:delete")
    public Result<String> delete(@PathVariable Long id) {
        roleService.deleteRole(id);
        return Result.success("删除成功");
    }

    @GetMapping("/{id}/permissions")
    @RequirePermission("role:assignPermission")
    public Result<List<Long>> rolePermissionIds(@PathVariable Long id) {
        return Result.success(roleService.getRolePermissionIds(id));
    }

    @PostMapping("/assignPermission")
    @RequirePermission("role:assignPermission")
    public Result<String> assignPermission(@Valid @RequestBody AssignPermissionDTO dto) {
        roleService.assignPermission(dto);
        return Result.success("分配成功");
    }

    @PostMapping("/assignUser")
    @RequirePermission("role:assignUser")
    public Result<String> assignUser(@Valid @RequestBody AssignUserDTO dto) {
        roleService.assignUser(dto);
        return Result.success("分配成功");
    }
}