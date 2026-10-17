package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.AiSessionDTO;
import com.sentinel.sentinel_x.entity.AiSession;
import com.sentinel.sentinel_x.service.AiSessionService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

@RestController
@RequestMapping("/api/internal/ai-session")
@RequiredArgsConstructor
public class InternalAiSessionController {

    private final AiSessionService aiSessionService;

    @PostMapping
    public Result<AiSession> create(@RequestHeader(value = "X-User-Id", required = false) Long userId,
                                     @Valid @RequestBody AiSessionDTO dto) {
        if (userId == null) throw new BusinessException(ErrorCode.PARAM_ERROR, "X-User-Id 必填");
        return Result.success(aiSessionService.create(dto, userId));
    }

    @PutMapping("/{sessionId}")
    public Result<AiSession> update(@RequestHeader(value = "X-User-Id", required = false) Long userId,
                                     @PathVariable String sessionId,
                                     @RequestBody AiSessionDTO dto) {
        if (userId == null) throw new BusinessException(ErrorCode.PARAM_ERROR, "X-User-Id 必填");
        return Result.success(aiSessionService.update(sessionId, userId, dto));
    }

    @GetMapping("/{sessionId}")
    public Result<Map<String, Object>> get(@RequestHeader(value = "X-User-Id", required = false) Long userId,
                                            @PathVariable String sessionId) {
        if (userId == null) throw new BusinessException(ErrorCode.PARAM_ERROR, "X-User-Id 必填");
        return Result.success(aiSessionService.getDecryptedForCall(sessionId, userId));
    }
}
