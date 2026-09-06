package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.annotation.AuditLog;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.LoginContextDTO;
import com.sentinel.sentinel_x.dto.LoginDTO;
import com.sentinel.sentinel_x.dto.LoginResponseDTO;
import com.sentinel.sentinel_x.dto.RefreshTokenDTO;
import com.sentinel.sentinel_x.dto.RegisterDTO;
import com.sentinel.sentinel_x.entity.UserAccount;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.service.CaptchaService;
import com.sentinel.sentinel_x.utils.IpUtils;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import jakarta.servlet.http.HttpServletRequest;

@RestController
@RequestMapping("/api/auth")
public class UserAccountController {

    private final UserAccountService userAccountService;
    private final CaptchaService captchaService;

    public UserAccountController(UserAccountService userAccountService, CaptchaService captchaService) {
        this.userAccountService = userAccountService;
        this.captchaService = captchaService;
    }

    @PostMapping("/register")
    @AuditLog("用户注册")
    public Result<String> register(@Valid @RequestBody RegisterDTO registerDTO) {
        // Controller层不再显式调用验证码校验，交给Service层处理
        // 但需要将验证码参数传递给Service
        UserAccount userAccount = new UserAccount();
        userAccount.setUsername(registerDTO.getUsername());
        userAccount.setPassword(registerDTO.getPassword());

        // 调用Service时传入验证码参数，由Service层校验
        String result = userAccountService.register(
                userAccount,
                registerDTO.getCaptchaId(),
                registerDTO.getCaptchaCode()
        );
        return Result.success(result);
    }

    @PostMapping("/login")
    @AuditLog("用户登录")
    public Result<LoginResponseDTO> login(@Valid @RequestBody LoginDTO loginDTO, HttpServletRequest request) {
        String ip = IpUtils.getClientIp(request);
        String deviceCode = request.getHeader("User-Agent");
        LoginContextDTO context = new LoginContextDTO();
        context.setIp(ip);
        context.setDeviceCode(deviceCode);
        return Result.success(userAccountService.login(loginDTO, context));
    }

    @PostMapping("/refresh")
    public Result<LoginResponseDTO> refresh(@RequestBody RefreshTokenDTO dto) {
        LoginResponseDTO response = userAccountService.refreshToken(dto.getRefreshToken());
        return Result.success(response);
    }

    @PostMapping("/logout")
    public Result<String> logout(HttpServletRequest request) {
        String authorization = request.getHeader("Authorization");
        if (authorization == null || !authorization.startsWith("Bearer ")) {
            throw new BusinessException(ErrorCode.TOKEN_INVALID, "token不存在");
        }
        String token = authorization.substring(7);
        userAccountService.logout(token);
        return Result.success("logout success");
    }
}