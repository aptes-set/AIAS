package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.dto.AssignPermissionDTO;
import com.sentinel.sentinel_x.dto.AssignUserDTO;
import com.sentinel.sentinel_x.dto.RoleDTO;
import com.sentinel.sentinel_x.entity.Role;

import java.util.List;

public interface RoleService {
    IPage<Role> getRolePage(Integer pageNum, Integer pageSize);
    void addRole(RoleDTO dto);
    void updateRole(RoleDTO dto);
    void deleteRole(Long roleId);
    List<Long> getRolePermissionIds(Long roleId);
    void assignPermission(AssignPermissionDTO dto);
    void assignUser(AssignUserDTO dto);
}