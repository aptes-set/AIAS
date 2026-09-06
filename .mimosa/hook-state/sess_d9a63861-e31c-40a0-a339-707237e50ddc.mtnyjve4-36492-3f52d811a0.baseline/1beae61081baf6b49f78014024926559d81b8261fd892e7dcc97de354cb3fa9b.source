package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.LogQueryDTO;
import com.sentinel.sentinel_x.entity.OperationLog;
import com.sentinel.sentinel_x.service.OperationLogService;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/admin/logs")
public class AdminLogController {

    private final OperationLogService operationLogService;

    public AdminLogController(OperationLogService operationLogService) {
        this.operationLogService = operationLogService;
    }

    @GetMapping
    @RequirePermission("log:list")
    public Result<IPage<OperationLog>> list(LogQueryDTO dto) {
        return Result.success(operationLogService.getLogPage(dto));
    }

    @GetMapping("/{id}")
    @RequirePermission("log:detail")
    public Result<OperationLog> detail(@PathVariable Long id) {
        return Result.success(operationLogService.getLogDetail(id));
    }
}