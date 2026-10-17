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
    public Result<IPage<HttpExchange>> list(@RequestParam(required = false) Long taskId,
                                             @RequestParam(required = false) String sessionId,
                                             @RequestParam(required = false) String label,
                                             @RequestParam(defaultValue = "1") int page,
                                             @RequestParam(defaultValue = "20") int size) {
        return Result.success(httpExchangeService.pageByUser(
                uid(), taskId, sessionId, label, page, size));
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}
