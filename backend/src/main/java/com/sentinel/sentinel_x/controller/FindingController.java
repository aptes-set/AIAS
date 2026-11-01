package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.FindingTransitionDTO;
import com.sentinel.sentinel_x.entity.Finding;
import com.sentinel.sentinel_x.service.FindingService;
import com.sentinel.sentinel_x.service.UserAccountService;
import lombok.RequiredArgsConstructor;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api/finding")
@RequiredArgsConstructor
public class FindingController {

    private final FindingService findingService;
    private final UserAccountService userAccountService;

    @GetMapping("/{taskId}")
    @RequirePermission("vuln:read")
    public Result<List<Finding>> list(@PathVariable String taskId,
                                       @RequestParam(required = false) String severity,
                                       @RequestParam(required = false) String status,
                                       @RequestParam(required = false) String vulnType) {
        Long id = numericTaskId(taskId);
        if (id == null) return Result.success(List.of());
        return Result.success(findingService.list(id, uid(), severity, status, vulnType));
    }

    /** 分页列表：前端 Finding 页使用，避免一次拉全量。 */
    @GetMapping("/{taskId}/page")
    @RequirePermission("vuln:read")
    public Result<IPage<Finding>> page(@PathVariable String taskId,
                                       @RequestParam(defaultValue = "1") int pageNum,
                                       @RequestParam(defaultValue = "20") int pageSize,
                                       @RequestParam(required = false) String severity,
                                       @RequestParam(required = false) String status,
                                       @RequestParam(required = false) String vulnType) {
        Long id = numericTaskId(taskId);
        if (id == null) return Result.success(new Page<>(pageNum, pageSize));
        return Result.success(findingService.page(id, uid(), pageNum, pageSize,
                severity, status, vulnType));
    }

    @GetMapping("/{taskId}/{id}")
    @RequirePermission("vuln:read")
    public Result<Finding> get(@PathVariable String taskId, @PathVariable Long id) {
        Long tid = numericTaskId(taskId);
        if (tid == null) return Result.success(null);
        return Result.success(findingService.get(tid, id, uid()));
    }

    @PostMapping("/{taskId}/{id}/transition")
    @RequirePermission("vuln:write")
    public Result<Finding> transition(@PathVariable String taskId,
                                       @PathVariable Long id,
                                       @RequestBody FindingTransitionDTO dto) {
        if (dto.getVerifiedBy() == null) dto.setVerifiedBy("human");
        Long tid = numericTaskId(taskId);
        if (tid == null) return Result.success(null);
        return Result.success(findingService.transition(tid, id, dto, uid()));
    }

    /**
     * 旧 Finding 表是 Long；LLM-Core 是 UUID。
     * 用 UUID 前 15 个 hex 字符生成稳定 60-bit 别名，读与写入使用同一映射。
     */
    private Long numericTaskId(String raw) {
        if (raw == null || raw.isBlank()) return null;
        if (raw.matches("\\d+")) {
            try {
                return Long.parseLong(raw);
            } catch (NumberFormatException e) {
                return null;
            }
        }
        String hex = raw.replace("-", "");
        if (!hex.matches("[0-9a-fA-F]{15,}")) return null;
        try {
            return Long.parseLong(hex.substring(0, 15), 16);
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}