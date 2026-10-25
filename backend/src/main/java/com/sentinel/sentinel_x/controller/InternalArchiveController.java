package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.HttpExchangeArchiveService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

@RestController
@RequestMapping("/api/internal/archive")
@RequiredArgsConstructor
public class InternalArchiveController {

    private final HttpExchangeArchiveService archiveService;

    @PostMapping("/run")
    public Result<Map<String, Object>> run(
            @RequestParam(name = "days", defaultValue = "30") int days) {
        return Result.success(archiveService.archiveOlderThan(days));
    }

    @GetMapping("/{origId}")
    public Result<Map<String, Object>> restore(@PathVariable Long origId) throws Exception {
        Map<String, Object> r = archiveService.restore(origId);
        if (r == null) throw new BusinessException(404, "归档不存在");
        return Result.success(r);
    }
}