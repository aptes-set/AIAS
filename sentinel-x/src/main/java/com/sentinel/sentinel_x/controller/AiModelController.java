package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.entity.AiModel;
import com.sentinel.sentinel_x.service.AiModelService;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.service.WalletService;
import jakarta.validation.Valid;
import lombok.Data;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * AI 模型目录（商业化）：
 * - GET /api/ai/models：登录用户可选模型列表（含单价，供模型选择与积分预估）；
 * - 管理端增删改查：system:user:manage 权限。
 */
@RestController
@RequestMapping("/api/ai/models")
public class AiModelController {

    private final AiModelService aiModelService;
    private final WalletService walletService;
    private final UserAccountService userAccountService;

    public AiModelController(AiModelService aiModelService,
                             WalletService walletService,
                             UserAccountService userAccountService) {
        this.aiModelService = aiModelService;
        this.walletService = walletService;
        this.userAccountService = userAccountService;
    }

    /** 当前用户可选模型 + 余额（模型选择器一次拉全） */
    @GetMapping
    public Result<Map<String, Object>> listForUser() {
        List<AiModel> models = aiModelService.listEnabled();
        var balance = walletService.getOrCreateWallet(currentUserId()).getBalance();
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("models", models);
        data.put("balance", balance);
        return Result.success(data);
    }

    // ---------------- 管理端 ----------------

    @GetMapping("/admin/all")
    @RequirePermission("system:user:manage")
    public Result<List<AiModel>> listAll() {
        return Result.success(aiModelService.listAll());
    }

    @PostMapping("/admin")
    @RequirePermission("system:user:manage")
    public Result<AiModel> create(@Valid @RequestBody AiModel model) {
        return Result.success(aiModelService.create(model));
    }

    @PutMapping("/admin/{id}")
    @RequirePermission("system:user:manage")
    public Result<AiModel> update(@PathVariable Long id, @RequestBody AiModel patch) {
        return Result.success(aiModelService.update(id, patch));
    }

    @DeleteMapping("/admin/{id}")
    @RequirePermission("system:user:manage")
    public Result<Void> delete(@PathVariable Long id) {
        aiModelService.delete(id);
        return Result.success(null);
    }

    /** 与 AiProxyController 同口径：用户名 → 用户 ID */
    private Long currentUserId() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        return userAccountService.getUserIdByUsername(authentication.getName());
    }
}
