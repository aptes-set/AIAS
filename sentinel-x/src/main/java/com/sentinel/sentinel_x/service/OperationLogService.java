package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.dto.LogQueryDTO;
import com.sentinel.sentinel_x.entity.OperationLog;

public interface OperationLogService {
    IPage<OperationLog> getLogPage(LogQueryDTO dto);
    OperationLog getLogDetail(Long id);
}