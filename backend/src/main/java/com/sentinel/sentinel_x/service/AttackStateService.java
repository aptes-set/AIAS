package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.dto.AttackStateClaimResult;
import com.sentinel.sentinel_x.dto.AttackStatePatchDTO;
import com.sentinel.sentinel_x.dto.AttackStateUpsertDTO;
import com.sentinel.sentinel_x.entity.AttackState;

import java.util.List;

public interface AttackStateService {

    /** 创建节点（taskId + nodeId 幂等） */
    AttackState create(Long taskId, AttackStateUpsertDTO dto);

    /** 按 taskId + nodeId 查 */
    AttackState get(Long taskId, String nodeId);

    /** 全部节点（按 id 升序） */
    List<AttackState> list(Long taskId);

    /** CAS 更新（expectedVersion 必填，冲突抛 409） */
    AttackState patch(Long taskId, String nodeId, AttackStatePatchDTO dto);

    /** 原子 claim（pending → verifying，attempts+1，version+1） */
    AttackStateClaimResult claim(Long taskId, String nodeId);

    /** 找一个候选可 claim 节点（不修改状态） */
    AttackState nextClaimable(Long taskId);
}