package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.dto.ApprovalCreateDTO;
import com.sentinel.sentinel_x.entity.ApprovalRequest;

import java.util.List;

/**
 * 高风险动作审批服务（P1）。
 *
 * <p>批准语义：{@code status=approved} 的动作才允许被执行；
 * {@code pending} 一律阻塞；{@code expired} 视同拒绝。</p>
 */
public interface ApprovalService {

    ApprovalRequest create(ApprovalCreateDTO dto, Long userId);

    ApprovalRequest get(Long id, Long userId);

    /** 某任务的审批列表；status 可空 */
    List<ApprovalRequest> listByTask(Long taskId, Long userId, String status);

    /** 待我审批（只返回仍有效的 pending） */
    List<ApprovalRequest> listPending(Long userId);

    /**
     * 批准/拒绝。
     *
     * @param decision approve | reject
     */
    ApprovalRequest decide(Long id, String decision, String reason, Long userId);

    /** 带审批作用域（once|task）的决定；旧接口默认 once。 */
    ApprovalRequest decide(Long id, String decision, String reason, String scope, Long userId);

    /** 消费 once 审批（执行成功后调用）；task/已消费幂等返回。 */
    ApprovalRequest consume(Long id, Long userId);

    /** 把过期的 pending 标为 expired，返回处理条数（列表/决策前调用） */
    int expireStale(Long taskId, Long userId);
}
