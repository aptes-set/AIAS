package com.sentinel.sentinel_x.service;

import java.util.List;
import java.util.Map;

/**
 * 任务状态机 + finding 状态历史（MySQL 侧）。语义对齐 sqlite 侧
 * {@code ai-platform/app/db/state_machine.py}（task_state / task_transition /
 * finding_status_history），迁移矩阵：
 *
 * <pre>
 *   WAITING  → {RUNNING, STOPPED}
 *   RUNNING  → {FINISHED, FAILED, STOPPED}
 *   FINISHED → {WAITING}
 *   FAILED   → {WAITING}
 *   STOPPED  → {WAITING}
 * </pre>
 *
 * <p>终态之间互不覆盖（对齐 ARTEX {@code db/tasks.go::SetTerminalStatusGuarded}
 * 「第一个终态赢」）；终态回 WAITING 是重跑（对齐 {@code SetStatus} 允许非终态回退）。</p>
 */
public interface TaskStateMachineService {

    /** 初始态（与 sqlite 侧 INITIAL_TASK_STATE 一致）。 */
    String INITIAL_TASK_STATE = "WAITING";

    /** 幂等建初始行（WAITING / version=0），返回当前投影；已存在时原样返回。 */
    Map<String, Object> ensureTaskState(String taskId);

    /**
     * 把任务迁到 {@code toState}：先判合法性，再 CAS 更新 task_state，成功写 task_transition。
     *
     * <p><b>冲突语义（选定一种，调用方按此处理）</b>：CAS 未抢到（version 过期）时
     * <b>返回 {@code false}</b>，不抛异常；调用方决定重新读取状态后重试还是回队。
     * 非法迁移 / 未知状态 / task_state 无此行 / actor 为空 抛
     * {@link com.sentinel.sentinel_x.common.BusinessException}，且库内零变化。</p>
     *
     * @return true = 迁移成功并已落一条 task_transition；false = CAS 冲突（被别人抢先）
     */
    boolean transition(String taskId, String toState, String actor, String reason);

    /** 读投影：{@code taskId / state / version / updatedAt}；无此行抛 BusinessException。 */
    Map<String, Object> currentState(String taskId);

    /**
     * 从 WAITING 起按 task_transition（id ASC）重放，校验每条边的 from 连续且合法，
     * 最后断言重放终点 == task_state.state。任何不一致抛 BusinessException（不一致即数据完整性问题）。
     *
     * @return 重放出的历史（每行 id/taskId/fromState/toState/actor/reason/createdAt）
     */
    List<Map<String, Object>> replay(String taskId);

    /**
     * 记录 finding 状态变更到 finding_status_history。
     *
     * <p>白名单 = {@code FINDING_STATUSES}（九档，逐字照 ai-platform/app/findings/store.py）。
     * 同状态重复提交不写历史（changed=false）。</p>
     */
    Map<String, Object> transitionFinding(long findingId, String toStatus, String actor);
}
