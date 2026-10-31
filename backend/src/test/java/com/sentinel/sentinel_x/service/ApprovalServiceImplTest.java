package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.dto.ApprovalCreateDTO;
import com.sentinel.sentinel_x.entity.ApprovalRequest;
import com.sentinel.sentinel_x.mapper.ApprovalRequestMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 审批业务规则测试（P1）。
 *
 * 这些规则是"审批门禁"的可信基础，必须用测试钉死：
 * 拒绝必须写原因、过期视同拒绝、已决策不可改判、非本人不可决策。
 */
class ApprovalServiceImplTest {

    private ApprovalRequestMapper mapper;
    private ApprovalServiceImpl service;

    @BeforeEach
    void setUp() {
        mapper = mock(ApprovalRequestMapper.class);
        service = new ApprovalServiceImpl(mapper);
    }

    private ApprovalRequest pending(Long id, Long userId, LocalDateTime expiresAt) {
        ApprovalRequest r = new ApprovalRequest();
        r.setId(id);
        r.setTaskId(91L);
        r.setUserId(userId);
        r.setAction("execute_code");
        r.setRiskLevel("high");
        r.setStatus("pending");
        r.setExpiresAt(expiresAt);
        return r;
    }

    @Test
    void createDefaultsToPendingHighRiskAndThirtyMinutes() {
        ApprovalCreateDTO dto = new ApprovalCreateDTO();
        dto.setTaskId(91L);
        dto.setAction("execute_code");

        ApprovalRequest saved = service.create(dto, 1L);

        assertThat(saved.getStatus()).isEqualTo("pending");
        assertThat(saved.getRiskLevel()).isEqualTo("high");
        assertThat(saved.getUserId()).isEqualTo(1L);
        assertThat(saved.getExpiresAt()).isAfter(LocalDateTime.now().plusMinutes(25));
        verify(mapper).insert(any(ApprovalRequest.class));
    }

    @Test
    void createRedactsSecretsInPayload() {
        ApprovalCreateDTO dto = new ApprovalCreateDTO();
        dto.setTaskId(91L);
        dto.setAction("execute_code");
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("url", "https://app.test/x");
        payload.put("password", "P@ssw0rd!");
        dto.setPayload(payload);

        ApprovalRequest saved = service.create(dto, 1L);

        @SuppressWarnings("unchecked")
        Map<String, Object> stored = (Map<String, Object>) saved.getPayload();
        assertThat(stored.get("url")).isEqualTo("https://app.test/x");
        assertThat(stored.get("password")).isEqualTo("***");
    }

    @Test
    void createRejectsUnknownRiskLevel() {
        ApprovalCreateDTO dto = new ApprovalCreateDTO();
        dto.setTaskId(91L);
        dto.setAction("x");
        dto.setRiskLevel("catastrophic");

        assertThatThrownBy(() -> service.create(dto, 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("riskLevel");
        verify(mapper, never()).insert((ApprovalRequest) any());
    }

    @Test
    void approveMovesToApprovedAndRecordsDecider() {
        when(mapper.selectById(5L)).thenReturn(pending(5L, 1L, LocalDateTime.now().plusMinutes(10)));

        ApprovalRequest result = service.decide(5L, "approve", null, 1L);

        assertThat(result.getStatus()).isEqualTo("approved");
        assertThat(result.getDecidedBy()).isEqualTo(1L);
        assertThat(result.getDecidedAt()).isNotNull();
        verify(mapper).updateById(result);
    }

    @Test
    void rejectRequiresReason() {
        when(mapper.selectById(6L)).thenReturn(pending(6L, 1L, LocalDateTime.now().plusMinutes(10)));

        assertThatThrownBy(() -> service.decide(6L, "reject", "  ", 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("原因");

        verify(mapper, never()).updateById((ApprovalRequest) any());
    }

    @Test
    void rejectWithReasonIsAccepted() {
        when(mapper.selectById(7L)).thenReturn(pending(7L, 1L, LocalDateTime.now().plusMinutes(10)));

        ApprovalRequest result = service.decide(7L, "reject", "客户要求下班后再做", 1L);

        assertThat(result.getStatus()).isEqualTo("rejected");
        assertThat(result.getReason()).contains("客户要求");
    }

    @Test
    void alreadyDecidedCannotBeChanged() {
        ApprovalRequest approved = pending(8L, 1L, LocalDateTime.now().plusMinutes(10));
        approved.setStatus("approved");
        when(mapper.selectById(8L)).thenReturn(approved);

        assertThatThrownBy(() -> service.decide(8L, "reject", "反悔", 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("已处理");
    }

    @Test
    void nonOwnerCannotDecide() {
        when(mapper.selectById(9L)).thenReturn(pending(9L, 2L, LocalDateTime.now().plusMinutes(10)));

        assertThatThrownBy(() -> service.decide(9L, "approve", null, 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("无权");
    }

    @Test
    void expiredPendingIsMarkedExpiredAndCannotBeApproved() {
        ApprovalRequest expired = pending(10L, 1L, LocalDateTime.now().minusMinutes(1));
        when(mapper.selectById(10L)).thenReturn(expired);

        assertThatThrownBy(() -> service.decide(10L, "approve", null, 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("已处理");

        ArgumentCaptor<ApprovalRequest> captor = ArgumentCaptor.forClass(ApprovalRequest.class);
        verify(mapper).updateById(captor.capture());
        assertThat(captor.getValue().getStatus()).isEqualTo("expired");
    }

    @Test
    void invalidDecisionWordIsRejected() {
        when(mapper.selectById(11L)).thenReturn(pending(11L, 1L, LocalDateTime.now().plusMinutes(5)));

        assertThatThrownBy(() -> service.decide(11L, "maybe", null, 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("decision");
    }

    @Test
    void aliasesAreAccepted() {
        when(mapper.selectById(12L)).thenReturn(pending(12L, 1L, LocalDateTime.now().plusMinutes(5)));
        assertThat(service.decide(12L, "allow", null, 1L).getStatus()).isEqualTo("approved");

        when(mapper.selectById(13L)).thenReturn(pending(13L, 1L, LocalDateTime.now().plusMinutes(5)));
        assertThat(service.decide(13L, "DENY", "不行", 1L).getStatus()).isEqualTo("rejected");
    }

    @Test
    void createDefaultsToOnceScope() {
        ApprovalCreateDTO dto = new ApprovalCreateDTO();
        dto.setTaskId(91L);
        dto.setAction("execute_code");
        assertThat(service.create(dto, 1L).getScope()).isEqualTo("once");
    }

    @Test
    void taskScopeIsNotConsumedButOnceIs() {
        ApprovalRequest task = pending(1L, 1L, null);
        when(mapper.selectById(1L)).thenReturn(task);
        ApprovalRequest approvedTask = service.decide(1L, "approve", "", "task", 1L);
        assertThat(approvedTask.getScope()).isEqualTo("task");
        assertThat(service.consume(1L, 1L).getConsumedAt()).isNull();

        ApprovalRequest once = pending(2L, 1L, null);
        when(mapper.selectById(2L)).thenReturn(once);
        service.decide(2L, "approve", "", "once", 1L);
        ApprovalRequest consumed = service.consume(2L, 1L);
        assertThat(consumed.getConsumedAt()).isNotNull();
        assertThat(service.consume(2L, 1L).getConsumedAt()).isEqualTo(consumed.getConsumedAt());
    }

    @Test
    void invalidScopeIsRejected() {
        when(mapper.selectById(1L)).thenReturn(pending(1L, 1L, null));
        assertThatThrownBy(() -> service.decide(1L, "approve", "", "forever", 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("scope");
    }

    @Test
    void createReusesExistingPendingForSameTaskAndAction() {
        ApprovalRequest existing = pending(77L, 1L, null);
        existing.setAction("execute_code");
        when(mapper.selectOne(any())).thenReturn(existing);
        ApprovalCreateDTO dto = new ApprovalCreateDTO();
        dto.setTaskId(91L);
        dto.setAction("execute_code");
        ApprovalRequest saved = service.create(dto, 1L);
        assertThat(saved.getId()).isEqualTo(77L);
        verify(mapper, never()).insert(any(ApprovalRequest.class));
    }
}
