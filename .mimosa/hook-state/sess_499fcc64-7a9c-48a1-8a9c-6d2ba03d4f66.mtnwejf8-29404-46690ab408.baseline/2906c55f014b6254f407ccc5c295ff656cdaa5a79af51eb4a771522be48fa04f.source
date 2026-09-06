package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.dto.PermissionDTO;
import com.sentinel.sentinel_x.entity.Permission;

public interface PermissionService {
    IPage<Permission> getPermissionPage(Integer pageNum, Integer pageSize);
    void addPermission(PermissionDTO dto);
    void updatePermission(PermissionDTO dto);
    void deletePermission(Long id);
}