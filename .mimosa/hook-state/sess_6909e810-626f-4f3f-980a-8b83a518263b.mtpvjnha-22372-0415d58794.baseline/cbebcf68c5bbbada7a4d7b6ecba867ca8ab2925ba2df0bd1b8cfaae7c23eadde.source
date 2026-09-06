package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotNull;

public class UserStatusDTO {
    @NotNull(message = "用户ID不能为空")
    private Long userId;
    @NotNull(message = "状态不能为空")
    private Integer status; // 1启用 0禁用
    public Long getUserId(){
        return userId;
    }
    public void setUserId(Long userId){
        this.userId = userId;
    }
    public Integer getStatus(){
        return status;
    }
    public void setStatus(Integer status){
        this.status = status;
    }

    // getter/setter...
}