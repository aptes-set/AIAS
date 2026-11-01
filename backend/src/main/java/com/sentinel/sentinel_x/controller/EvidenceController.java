package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.entity.HttpExchange;
import com.sentinel.sentinel_x.service.HttpExchangeService;
import com.sentinel.sentinel_x.service.UserAccountService;
import lombok.RequiredArgsConstructor;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/evidence")
@RequiredArgsConstructor
public class EvidenceController {

    private final HttpExchangeService httpExchangeService;
    private final UserAccountService userAccountService;

    @GetMapping("/http-exchange")
    public Result<IPage<HttpExchange>> list(@RequestParam(required = false) String taskId,
                                             @RequestParam(required = false) String sessionId,
                                             @RequestParam(required = false) String label,
                                             @RequestParam(defaultValue = "1") int page,
                                             @RequestParam(defaultValue = "20") int size) {
        Long tid = aliasTaskId(taskId);
        return Result.success(httpExchangeService.pageByUser(
                uid(), tid, sessionId, label, page, size));
    }

    @GetMapping("/http-exchange/{id}")
    public Result<HttpExchange> detail(@PathVariable Long id) {
        HttpExchange row = httpExchangeService.getById(id);
        if (row == null || !uid().equals(row.getUserId())) {
            return Result.error(404, "evidence not found");
        }
        return Result.success(row);
    }

    private Long aliasTaskId(String raw) {
        if (raw == null || raw.isBlank()) return null;
        if (raw.matches("\\d+")) return Long.parseLong(raw);
        String hex = raw.replace("-", "");
        if (!hex.matches("[0-9a-fA-F]{15,}")) return null;
        return Long.parseLong(hex.substring(0, 15), 16);
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}
