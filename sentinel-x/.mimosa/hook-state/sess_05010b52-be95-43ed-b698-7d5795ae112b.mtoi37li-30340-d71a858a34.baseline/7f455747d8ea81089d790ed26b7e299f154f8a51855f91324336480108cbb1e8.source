package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.PermissionDTO;
import com.sentinel.sentinel_x.entity.Permission;
import com.sentinel.sentinel_x.entity.RolePermission;
import com.sentinel.sentinel_x.mapper.PermissionMapper;
import com.sentinel.sentinel_x.mapper.RolePermissionMapper;
import com.sentinel.sentinel_x.service.PermissionService;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
@RequiredArgsConstructor
public class PermissionServiceImpl implements PermissionService {

    private final PermissionMapper permissionMapper;
    private final RolePermissionMapper rolePermissionMapper;

    @Override
    public IPage<Permission> getPermissionPage(Integer pageNum, Integer pageSize) {
        Page<Permission> page = new Page<>(pageNum, pageSize);
        return permissionMapper.selectPage(page, null);
    }

    @Override
    public void addPermission(PermissionDTO dto) {
        Permission permission = new Permission();
        permission.setPermName(dto.getPermName());
        permission.setPermCode(dto.getPermCode());
        permission.setPermType(dto.getPermType());
        permission.setParentId(dto.getParentId() != null ? dto.getParentId() : 0L);
        permission.setPath(dto.getPath());
        permission.setMethod(dto.getMethod());
        permissionMapper.insert(permission);
    }

    @Override
    public void updatePermission(PermissionDTO dto) {
        if (dto.getId() == null) throw new BusinessException(ErrorCode.PARAM_ERROR, "权限ID不能为空");
        Permission permission = permissionMapper.selectById(dto.getId());
        if (permission == null) throw new BusinessException(ErrorCode.PERMISSION_NOT_FOUND, "权限不存在");
        permission.setPermName(dto.getPermName());
        permission.setPermCode(dto.getPermCode());
        permission.setPermType(dto.getPermType());
        permission.setParentId(dto.getParentId() != null ? dto.getParentId() : 0L);
        permission.setPath(dto.getPath());
        permission.setMethod(dto.getMethod());
        permissionMapper.updateById(permission);
    }

    @Override
    @Transactional
    public void deletePermission(Long id) {
        // 删除角色关联
        rolePermissionMapper.delete(new QueryWrapper<RolePermission>().eq("permission_id", id));
        permissionMapper.deleteById(id);
    }
}