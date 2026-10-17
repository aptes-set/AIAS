package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.AiSessionDTO;
import com.sentinel.sentinel_x.entity.AiSession;
import com.sentinel.sentinel_x.service.AiSessionService;
import com.sentinel.sentinel_x.service.UserAccountService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api/ai-session")
@RequiredArgsConstructor
public class AiSessionController {

    private final AiSessionService aiSessionService;
    private final UserAccountService userAccountService;

    @GetMapping
    public Result<List<AiSession>> list() {
        return Result.success(aiSessionService.listByUser(uid()));
    }

    @PostMapping
    public Result<AiSession> create(@Valid @RequestBody AiSessionDTO dto) {
        return Result.success(aiSessionService.create(dto, uid()));
    }

    @PutMapping("/{sessionId}")
    public Result<AiSession> update(@PathVariable String sessionId,
                                     @RequestBody AiSessionDTO dto) {
        return Result.success(aiSessionService.update(sessionId, uid(), dto));
    }

    @DeleteMapping("/{sessionId}")
    public Result<String> delete(@PathVariable String sessionId) {
        aiSessionService.delete(sessionId, uid());
        return Result.success("删除成功");
    }

    @PostMapping("/{sessionId}/verify")
    public Result<AiSession> verify(@PathVariable String sessionId) {
        AiSession s = aiSessionService.verify(sessionId, uid());
        return s == null ? Result.error(20001, "会话不存在") : Result.success(s);
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}
