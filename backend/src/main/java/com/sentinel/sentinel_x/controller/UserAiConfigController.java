package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.UserAiConfigDTO;
import com.sentinel.sentinel_x.entity.UserAiConfig;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.service.UserAiConfigService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api/user/ai-config")
@RequiredArgsConstructor
public class UserAiConfigController {

    private final UserAiConfigService userAiConfigService;
    private final UserAccountService userAccountService;

    @GetMapping
    public Result<List<UserAiConfig>> list() {
        return Result.success(userAiConfigService.list(uid()));
    }

    @PostMapping
    public Result<UserAiConfig> saveOrUpdate(@Valid @RequestBody UserAiConfigDTO dto) {
        return Result.success(userAiConfigService.saveOrUpdate(dto, uid()));
    }

    /** 设为默认 provider（14 个 AI 接口会用它） */
    @PutMapping("/{id}/default")
    public Result<String> setDefault(@PathVariable Long id) {
        userAiConfigService.setDefault(id, uid());
        return Result.success("已设为默认");
    }

    @DeleteMapping("/{id}")
    public Result<String> delete(@PathVariable Long id) {
        userAiConfigService.delete(id, uid());
        return Result.success("删除成功");
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}
