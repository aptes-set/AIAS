package com.sentinel.sentinel_x.dto;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import java.util.List;

public class AssignPermissionDTO {
    @NotNull(message = "角色ID不能为空")
    private Long roleId;
    @NotNull(message = "权限ID列表不能为空")
    private List<Long> permissionIds;

    public Long getRoleId() {
        return roleId;
    }

    public void setRoleId(Long roleId) {
        this.roleId = roleId;
    }

    public List<Long> getPermissionIds() {
        return permissionIds;
    }

    public void setPermissionIds(List<Long> permissionIds) {
        this.permissionIds = permissionIds;
    }
    // getter/setter...
}