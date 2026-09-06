package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;

public class PermissionDTO {
    private Long id;
    @NotBlank(message = "权限名称不能为空")
    private String permName;
    @NotBlank(message = "权限编码不能为空")
    private String permCode;
    private String permType;
    private Long parentId;
    private String path;
    private String method;

    public Long getId() {
        return id;
    }

    public void setId(Long id) {
        this.id = id;
    }

    public Long getParentId() {
        return parentId;
    }

    public String getMethod() {
        return method;
    }

    public String getPath() {
        return path;
    }

    public String getPermCode() {
        return permCode;
    }

    public String getPermName() {
        return permName;
    }

    public String getPermType() {
        return permType;
    }

    public void setMethod(String method) {
        this.method = method;
    }

    public void setParentId(Long parentId) {
        this.parentId = parentId;
    }

    public void setPath(String path) {
        this.path = path;
    }

    public void setPermCode(String permCode) {
        this.permCode = permCode;
    }

    public void setPermName(String permName) {
        this.permName = permName;
    }

    public void setPermType(String permType) {
        this.permType = permType;
    }

    // getter/setter...
}