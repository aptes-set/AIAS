package com.sentinel.sentinel_x.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.sentinel.sentinel_x.entity.FindingStatusHistory;

/**
 * {@code finding_status_history} 仓储，append-only：只 INSERT，按
 * {@code finding_id} + {@code id ASC} 读取（走 {@code idx_finding_status_history_finding}）。
 * 库上的 BEFORE UPDATE / BEFORE DELETE 触发器拒绝任何改删。
 */
public interface FindingStatusHistoryMapper extends BaseMapper<FindingStatusHistory> {
}
