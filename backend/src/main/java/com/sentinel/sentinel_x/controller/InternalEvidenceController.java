package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.HttpExchangeDTO;
import com.sentinel.sentinel_x.entity.HttpExchange;
import com.sentinel.sentinel_x.service.HttpExchangeService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.HashMap;
import java.util.Map;

@RestController
@RequestMapping("/api/internal/evidence")
@RequiredArgsConstructor
public class InternalEvidenceController {

    private final HttpExchangeService httpExchangeService;

    @PostMapping("/http-exchange")
    public Result<Map<String, Object>> write(@RequestHeader(value = "X-User-Id", required = false) Long userId,
                                              @Valid @RequestBody HttpExchangeDTO dto) {
        if (userId == null) throw new BusinessException(ErrorCode.PARAM_ERROR, "X-User-Id 必填");
        dto.setUserId(userId);
        Long id = httpExchangeService.save(dto);
        Map<String, Object> resp = new HashMap<>();
        resp.put("exchangeId", id);
        return Result.success(resp);
    }

    @GetMapping("/http-exchange/{id}")
    public Result<HttpExchange> get(@PathVariable Long id) {
        return Result.success(httpExchangeService.getById(id));
    }
}
