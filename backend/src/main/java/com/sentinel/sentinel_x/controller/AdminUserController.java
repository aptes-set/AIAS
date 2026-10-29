package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.UserPageDTO;
import com.sentinel.sentinel_x.dto.UserResetPasswordDTO;
import com.sentinel.sentinel_x.dto.UserStatusDTO;
import com.sentinel.sentinel_x.entity.UserAccount;
import com.sentinel.sentinel_x.service.UserAccountService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/admin/users")
public class AdminUserController {

    private final UserAccountService userAccountService;

    public AdminUserController(UserAccountService userAccountService) {
        this.userAccountService = userAccountService;
    }

    @GetMapping
    @RequirePermission("user:list")
    public Result<IPage<UserAccount>> list(UserPageDTO dto) {
        IPage<UserAccount> page = userAccountService.getUserPage(dto);
        page.getRecords().forEach(u -> u.setPassword(null)); // 不下发 BCrypt 摘要
        return Result.success(page);
    }

    @PutMapping("/status")
    @RequirePermission("user:status")
    public Result<String> updateStatus(@Valid @RequestBody UserStatusDTO dto) {
        userAccountService.updateUserStatus(dto);
        return Result.success("修改成功");
    }

    @PutMapping("/resetPassword")
    @RequirePermission("user:resetPassword")
    public Result<String> resetPassword(@Valid @RequestBody UserResetPasswordDTO dto) {
        userAccountService.resetUserPassword(dto);
        return Result.success("密码重置成功");
    }

    @DeleteMapping("/{id}")
    @RequirePermission("user:delete")
    public Result<String> delete(@PathVariable Long id) {
        userAccountService.deleteUser(id);
        return Result.success("删除成功");
    }
}