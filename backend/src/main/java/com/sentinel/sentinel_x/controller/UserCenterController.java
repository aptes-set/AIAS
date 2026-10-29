package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.UpdatePasswordDTO;
import com.sentinel.sentinel_x.entity.UserAccount;
import com.sentinel.sentinel_x.mapper.UserAccountMapper;
import com.sentinel.sentinel_x.service.PermissionCacheService;
import com.sentinel.sentinel_x.service.UserAccountService;
import jakarta.validation.Valid;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.web.bind.annotation.*;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/user")
public class UserCenterController {

    private final UserAccountMapper userAccountMapper;
    private final BCryptPasswordEncoder passwordEncoder;
    private final UserAccountService userAccountService;
    private final PermissionCacheService permissionCacheService;

    public UserCenterController(UserAccountMapper userAccountMapper,
                                BCryptPasswordEncoder passwordEncoder,
                                UserAccountService userAccountService,
                                PermissionCacheService permissionCacheService) {
        this.userAccountMapper = userAccountMapper;
        this.passwordEncoder = passwordEncoder;
        this.userAccountService = userAccountService;
        this.permissionCacheService = permissionCacheService;
    }

    // 获取当前用户信息
    @GetMapping("/profile")
    public Result<Map<String, Object>> profile() {
        String username = getCurrentUsername();
        UserAccount user = userAccountMapper.selectOne(
                new QueryWrapper<UserAccount>().eq("username", username)
        );
        if (user == null) {
            throw new BusinessException(ErrorCode.USER_NOT_FOUND, "用户不存在");
        }
        Map<String, Object> data = new HashMap<>();
        data.put("username", user.getUsername());
        data.put("lastLoginIp", user.getLastLoginIp());
        data.put("lastLoginTime", user.getLastLoginTime());
        data.put("status", user.getStatus());
        data.put("mustChangePassword", user.getMustChangePassword() != null && user.getMustChangePassword() == 1);
        return Result.success(data);
    }

    // 修改密码
    @PutMapping("/password")
    public Result<String> updatePassword(@Valid @RequestBody UpdatePasswordDTO dto) {
        String username = getCurrentUsername();
        UserAccount user = userAccountMapper.selectOne(
                new QueryWrapper<UserAccount>().eq("username", username)
        );
        if (user == null) {
            throw new BusinessException(ErrorCode.USER_NOT_FOUND, "用户不存在");
        }
        if (!passwordEncoder.matches(dto.getOldPassword(), user.getPassword())) {
            throw new BusinessException(ErrorCode.PASSWORD_ERROR, "旧密码错误");
        }
        user.setPassword(passwordEncoder.encode(dto.getNewPassword()));
        // 密码修改成功后清除"强制修改密码"标志
        user.setMustChangePassword(0);
        userAccountMapper.updateById(user);
        userAccountService.forceLogoutById(user.getId());
        return Result.success("密码修改成功，请重新登录");
    }

    private String getCurrentUsername() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        return authentication.getName();
    }
    @GetMapping("/permissions")
    public Result<List<String>> getPermissions() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        Long userId = userAccountService.getUserIdByUsername(username);
        List<String> permissions = permissionCacheService.getPermissions(username);
        return Result.success(permissions);
    }
}