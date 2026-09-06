package com.sentinel.sentinel_x.dto;

public class LoginResponseDTO {

    private String accessToken;

    private String refreshToken;

    private String username;

    /** 1 表示需强制修改密码（首次登录/管理员重置后），前端据此跳转修改密码页 */
    private Boolean mustChangePassword;


    public LoginResponseDTO(
            String accessToken,
            String refreshToken,
            String username
    ){
        this(accessToken, refreshToken, username, Boolean.FALSE);
    }

    public LoginResponseDTO(
            String accessToken,
            String refreshToken,
            String username,
            Boolean mustChangePassword
    ){
        this.accessToken = accessToken;
        this.refreshToken = refreshToken;
        this.username = username;
        this.mustChangePassword = mustChangePassword != null && mustChangePassword;
    }


    public String getAccessToken(){
        return accessToken;
    }


    public String getRefreshToken(){
        return refreshToken;
    }


    public String getUsername(){
        return username;
    }

    public Boolean getMustChangePassword(){
        return mustChangePassword;
    }
}
