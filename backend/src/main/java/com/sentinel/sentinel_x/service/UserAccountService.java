package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.dto.*;
import com.sentinel.sentinel_x.entity.UserAccount;

public interface UserAccountService {
    // 修改：增加验证码参数
    String register(UserAccount userAccount, String captchaId, String captchaCode);

    LoginResponseDTO refreshToken(String refreshToken);
    LoginResponseDTO login(LoginDTO loginDTO, LoginContextDTO loginContextDTO);
    Long getUserIdByUsername(String username);
    void logout(String token);
    IPage<UserAccount> getUserPage(UserPageDTO dto);
    void updateUserStatus(UserStatusDTO dto);
    void resetUserPassword(UserResetPasswordDTO dto);
    void deleteUser(Long userId);

    /** 强制下线（改密/禁用后撤销 token） */
    void forceLogoutById(Long userId);
}