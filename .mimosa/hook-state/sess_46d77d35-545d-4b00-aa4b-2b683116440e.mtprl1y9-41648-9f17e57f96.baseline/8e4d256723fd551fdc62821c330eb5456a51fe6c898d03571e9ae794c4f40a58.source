package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.DashboardService;
import com.sentinel.sentinel_x.service.UserAccountService;
import lombok.RequiredArgsConstructor;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/dashboard")
@RequiredArgsConstructor
public class DashboardController {

    private final DashboardService dashboardService;
    private final UserAccountService userAccountService;

    @GetMapping("/stats")
    public Result<Map<String, Object>> stats() {
        Long userId = getCurrentUserId();
        return Result.success(dashboardService.getStats(userId));
    }

    @GetMapping("/login-trend")
    public Result<List<Map<String, Object>>> loginTrend(@RequestParam(defaultValue = "7") int days) {
        if (days <= 0 || days > 30) {
            days = 7;
        }
        return Result.success(dashboardService.getLoginTrend(days));
    }

    @GetMapping("/vuln-distribution")
    public Result<Map<String, Long>> vulnDistribution() {
        Long userId = getCurrentUserId();
        return Result.success(dashboardService.getVulnDistribution(userId));
    }

    private Long getCurrentUserId() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        String username = authentication.getName();
        return userAccountService.getUserIdByUsername(username);
    }
}