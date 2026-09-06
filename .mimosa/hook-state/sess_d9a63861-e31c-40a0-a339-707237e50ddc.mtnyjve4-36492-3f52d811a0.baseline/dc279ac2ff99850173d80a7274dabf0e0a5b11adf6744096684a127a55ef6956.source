package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.AssignPermissionDTO;
import com.sentinel.sentinel_x.dto.AssignUserDTO;
import com.sentinel.sentinel_x.dto.RoleDTO;
import com.sentinel.sentinel_x.entity.Role;
import com.sentinel.sentinel_x.entity.RolePermission;
import com.sentinel.sentinel_x.entity.UserRole;
import com.sentinel.sentinel_x.mapper.RoleMapper;
import com.sentinel.sentinel_x.mapper.RolePermissionMapper;
import com.sentinel.sentinel_x.mapper.UserRoleMapper;
import com.sentinel.sentinel_x.service.PermissionCacheService;
import com.sentinel.sentinel_x.service.RoleService;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.List;

@Service
@RequiredArgsConstructor
public class RoleServiceImpl implements RoleService {

    private final RoleMapper roleMapper;
    private final RolePermissionMapper rolePermissionMapper;
    private final UserRoleMapper userRoleMapper;
    private final PermissionCacheService permissionCacheService;

    @Override
    public IPage<Role> getRolePage(Integer pageNum, Integer pageSize) {
        Page<Role> page = new Page<>(pageNum, pageSize);
        return roleMapper.selectPage(page, null);
    }

    @Override
    public void addRole(RoleDTO dto) {
        Role role = new Role();
        role.setRoleName(dto.getRoleName());
        role.setRoleCode(dto.getRoleCode());
        role.setDescription(dto.getDescription());
        roleMapper.insert(role);
    }

    @Override
    public void updateRole(RoleDTO dto) {
        if (dto.getId() == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "角色ID不能为空");
        }
        Role role = roleMapper.selectById(dto.getId());
        if (role == null) {
            throw new BusinessException(ErrorCode.ROLE_NOT_FOUND, "角色不存在");
        }
        role.setRoleName(dto.getRoleName());
        role.setRoleCode(dto.getRoleCode());
        role.setDescription(dto.getDescription());
        roleMapper.updateById(role);
        // 角色基础信息修改不影响权限缓存，不需要清理
    }

    @Override
    @Transactional
    public void deleteRole(Long roleId) {
        // 删除角色前，先解除用户与角色关联、角色与权限关联
        rolePermissionMapper.delete(new QueryWrapper<RolePermission>().eq("role_id", roleId));
        userRoleMapper.delete(new QueryWrapper<UserRole>().eq("role_id", roleId));
        roleMapper.deleteById(roleId);
        // 删除角色会影响权限，需要清理所有相关用户的权限缓存
        permissionCacheService.clearAllCache();
    }

    @Override
    public List<Long> getRolePermissionIds(Long roleId) {
        return rolePermissionMapper.selectList(new QueryWrapper<RolePermission>().eq("role_id", roleId))
                .stream()
                .map(RolePermission::getPermissionId)
                .toList();
    }

    @Override
    @Transactional
    public void assignPermission(AssignPermissionDTO dto) {
        // 先删除旧权限
        rolePermissionMapper.delete(new QueryWrapper<RolePermission>().eq("role_id", dto.getRoleId()));
        // 插入新权限
        for (Long permId : dto.getPermissionIds()) {
            RolePermission rp = new RolePermission();
            rp.setRoleId(dto.getRoleId());
            rp.setPermissionId(permId);
            rolePermissionMapper.insert(rp);
        }
        // 角色-权限关联变化，清理所有用户权限缓存（或仅清理拥有该角色的用户）
        permissionCacheService.clearAllCache();
    }

    @Override
    @Transactional
    public void assignUser(AssignUserDTO dto) {
        // 先删除旧角色
        userRoleMapper.delete(new QueryWrapper<UserRole>().eq("user_id", dto.getUserId()));
        // 插入新角色
        for (Long roleId : dto.getRoleIds()) {
            UserRole ur = new UserRole();
            ur.setUserId(dto.getUserId());
            ur.setRoleId(roleId);
            userRoleMapper.insert(ur);
        }
        // 只清理该用户的权限缓存
        permissionCacheService.clearCacheByUserId(dto.getUserId());
    }
}