package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.entity.Permission;
import com.sentinel.sentinel_x.entity.Role;
import com.sentinel.sentinel_x.mapper.PermissionMapper;
import com.sentinel.sentinel_x.mapper.RoleMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

import java.util.List;
import java.util.stream.Collectors;

@Service
@RequiredArgsConstructor
public class UserPermissionService {

    private final RoleMapper roleMapper;
    private final PermissionMapper permissionMapper;

    public List<String> getPermissionCodes(Long userId) {
        List<Permission> permissions = permissionMapper.selectPermissionsByUserId(userId);
        return permissions.stream()
                .map(Permission::getPermCode)
                .collect(Collectors.toList());
    }

    public List<String> getRoleCodes(Long userId) {
        List<Role> roles = roleMapper.selectRolesByUserId(userId);
        return roles.stream()
                .map(Role::getRoleCode)
                .collect(Collectors.toList());
    }
}