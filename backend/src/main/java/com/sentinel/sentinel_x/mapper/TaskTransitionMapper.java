package com.sentinel.sentinel_x.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.sentinel.sentinel_x.entity.TaskTransition;

/**
 * {@code task_transition} 仓储，append-only：只由状态机 INSERT，重放时按
 * {@code task_id} + {@code id ASC} 读取（走 {@code idx_task_transition_task}）。
 * 库上的 BEFORE UPDATE / BEFORE DELETE 触发器拒绝任何改删。
 */
public interface TaskTransitionMapper extends BaseMapper<TaskTransition> {
}
