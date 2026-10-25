package com.sentinel.sentinel_x.controller;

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
    public Result<List<Finding>> list(@PathVariable Long taskId,
                                       @RequestParam(required = false) String severity,
                                       @RequestParam(required = false) String status,
                                       @RequestParam(required = false) String vulnType) {
        return Result.success(findingService.list(taskId, severity, status, vulnType));
    }

    @GetMapping("/{taskId}/{id}")
    public Result<Finding> get(@PathVariable Long taskId, @PathVariable Long id) {
        return Result.success(findingService.get(taskId, id));
    }

    @PostMapping("/{taskId}/{id}/transition")
    public Result<Finding> transition(@PathVariable Long taskId,
                                       @PathVariable Long id,
                                       @RequestBody FindingTransitionDTO dto) {
        if (dto.getVerifiedBy() == null) dto.setVerifiedBy("human");
        return Result.success(findingService.transition(taskId, id, dto));
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}