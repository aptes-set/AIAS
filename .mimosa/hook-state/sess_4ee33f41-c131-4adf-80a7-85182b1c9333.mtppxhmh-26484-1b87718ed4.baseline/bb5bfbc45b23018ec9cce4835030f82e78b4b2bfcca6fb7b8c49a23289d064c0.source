package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.MonitorService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * 系统监控接口：为前端 SystemMonitor 页面提供引擎心跳、队列、JVM 等实时数据。
 * 登录即可访问（不加 @RequirePermission），普通安全运营人员也需要查看监控。
 */
@RestController
@RequestMapping("/api/monitor")
public class MonitorController {

    private final MonitorService monitorService;

    public MonitorController(MonitorService monitorService) {
        this.monitorService = monitorService;
    }

    @GetMapping("/overview")
    public Result<Map<String, Object>> overview() {
        return Result.success(monitorService.getOverview());
    }

    @GetMapping("/engines")
    public Result<List<Map<String, Object>>> engines() {
        return Result.success(monitorService.getEngines());
    }
}
