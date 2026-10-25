package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.dto.AttackStateClaimResult;
import com.sentinel.sentinel_x.dto.AttackStatePatchDTO;
import com.sentinel.sentinel_x.dto.AttackStateUpsertDTO;
import com.sentinel.sentinel_x.entity.AttackState;

import java.util.List;
import java.util.Map;

public interface AttackStateService {

    AttackState create(Long taskId, AttackStateUpsertDTO dto);
    AttackState get(Long taskId, String nodeId);
    List<AttackState> list(Long taskId);
    AttackState patch(Long taskId, String nodeId, AttackStatePatchDTO dto);
    AttackStateClaimResult claim(Long taskId, String nodeId);
    AttackState nextClaimable(Long taskId);

    /**
     * 6.0 0.12：回收僵死 intent。
     * taskId 为 null 时全库扫，否则只扫该任务。
     */
    Map<String, Object> reapStale(Long taskId, int staleMinutes);
}