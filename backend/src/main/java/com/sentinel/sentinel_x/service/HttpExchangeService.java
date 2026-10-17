package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.dto.HttpExchangeDTO;
import com.sentinel.sentinel_x.entity.HttpExchange;

public interface HttpExchangeService {
    Long save(HttpExchangeDTO dto);
    HttpExchange getById(Long id);
    IPage<HttpExchange> pageByUser(Long userId, Long taskId, String sessionId,
                                   String label, int pageNum, int pageSize);
}
