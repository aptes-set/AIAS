package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.entity.AiModel;
import com.sentinel.sentinel_x.service.AiModelService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * AI 模型目录：
 * - GET /api/ai/models：登录用户可选模型列表（供模型选择器）；
 * - 管理端增删改查：system:user:manage 权限。
 *
 * BYOK 模式下不再返回用户余额（积分体系已移除），由用户自行配置自己的 API Key。
 */
@RestController
@RequestMapping("/api/ai/models")
public class AiModelController {

    private final AiModelService aiModelService;

    public AiModelController(AiModelService aiModelService) {
        this.aiModelService = aiModelService;
    }

    /** 当前用户可选模型列表 */
    @GetMapping
    public Result<List<AiModel>> listForUser() {
        return Result.success(aiModelService.listEnabled());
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
}
