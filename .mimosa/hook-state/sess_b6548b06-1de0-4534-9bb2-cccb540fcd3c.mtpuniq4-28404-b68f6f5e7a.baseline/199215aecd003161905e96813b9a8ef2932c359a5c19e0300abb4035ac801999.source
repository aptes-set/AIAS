package com.sentinel.sentinel_x.service;


import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.dto.LogQueryDTO;
import com.sentinel.sentinel_x.entity.OperationLog;
import com.sentinel.sentinel_x.mapper.OperationLogMapper;
import com.sentinel.sentinel_x.service.OperationLogService;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

@Service
@RequiredArgsConstructor
public class OperationLogServiceImpl implements OperationLogService {

    private final OperationLogMapper operationLogMapper;

    @Override
    public IPage<OperationLog> getLogPage(LogQueryDTO dto) {
        Page<OperationLog> page = new Page<>(dto.getPageNum(), dto.getPageSize());
        QueryWrapper<OperationLog> wrapper = new QueryWrapper<>();
        if (StringUtils.hasText(dto.getUsername())) {
            wrapper.like("username", dto.getUsername());
        }
        if (StringUtils.hasText(dto.getPath())) {
            wrapper.like("path", dto.getPath());
        }
        if (StringUtils.hasText(dto.getMethod())) {
            wrapper.eq("method", dto.getMethod());
        }
        if (StringUtils.hasText(dto.getStartTime())) {
            wrapper.ge("create_time", dto.getStartTime());
        }
        if (StringUtils.hasText(dto.getEndTime())) {
            wrapper.le("create_time", dto.getEndTime());
        }
        wrapper.orderByDesc("create_time");
        return operationLogMapper.selectPage(page, wrapper);
    }

    @Override
    public OperationLog getLogDetail(Long id) {
        return operationLogMapper.selectById(id);
    }
}