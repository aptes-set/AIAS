package com.sentinel.sentinel_x.dto;

import com.sentinel.sentinel_x.entity.AttackState;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * claim 结果（6.0 阶段 0 · 0.2）
 * claimed=true 时 state 为新状态；claimed=false 时 reason 说明原因
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class AttackStateClaimResult {
    private boolean claimed;
    private AttackState state;
    private String reason;

    public static AttackStateClaimResult ok(AttackState s) {
        return new AttackStateClaimResult(true, s, null);
    }

    public static AttackStateClaimResult fail(String reason) {
        return new AttackStateClaimResult(false, null, reason);
    }
}