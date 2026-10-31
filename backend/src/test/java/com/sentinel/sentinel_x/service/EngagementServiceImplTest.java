package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.dto.EngagementDTO;
import com.sentinel.sentinel_x.entity.Engagement;
import com.sentinel.sentinel_x.mapper.EngagementMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 交战规则测试（P1）：范围判定与"关闭后只读"。
 *
 * ScopePolicy 在内核里靠 {@link EngagementServiceImpl#isTargetAllowed} 做强制，
 * 所以这里的边界条件等价于"治理是否真的生效"。
 */
class EngagementServiceImplTest {

    private EngagementMapper mapper;
    private EngagementServiceImpl service;

    @BeforeEach
    void setUp() {
        mapper = mock(EngagementMapper.class);
        service = new EngagementServiceImpl(mapper);
    }

    private Engagement engagement(Long userId, String status, Object targets, Object exclusions) {
        Engagement e = new Engagement();
        e.setId(1L);
        e.setUserId(userId);
        e.setName("acme");
        e.setStatus(status);
        e.setRiskProfile("standard");
        e.setTargets(targets);
        e.setExclusions(exclusions);
        // active 交战的 P1 必填项：授权书编号 + 有效时间窗口
        e.setAuthorizationRef("AUTH-2026-001");
        e.setWindowStart(LocalDateTime.now().minusDays(1));
        e.setWindowEnd(LocalDateTime.now().plusDays(1));
        return e;
    }

    // ---------------------------------------------------------------- hostOf

    @Test
    void hostOfHandlesCommonForms() {
        assertThat(EngagementServiceImpl.hostOf("https://App.Test/path?x=1")).isEqualTo("app.test");
        assertThat(EngagementServiceImpl.hostOf("app.test:8443/login")).isEqualTo("app.test");
        assertThat(EngagementServiceImpl.hostOf("10.0.0.5")).isEqualTo("10.0.0.5");
        assertThat(EngagementServiceImpl.hostOf("")).isNull();
        assertThat(EngagementServiceImpl.hostOf(null)).isNull();
    }

    // ---------------------------------------------------------------- 范围

    @Test
    void noEngagementMeansNoConstraint() {
        assertThat(service.isTargetAllowed(null, 1L, "https://anything.test")).isTrue();
    }

    @Test
    void onlyActiveEngagementAllows() {
        when(mapper.selectById(1L)).thenReturn(
                engagement(1L, "paused", List.of(Map.of("value", "https://app.test")), List.of()));
        assertThat(service.isTargetAllowed(1L, 1L, "https://app.test")).isFalse();
    }

    @Test
    void activeWithoutAuthorizationIsDenied() {
        Engagement e = engagement(1L, "active", List.of(Map.of("value", "https://app.test")), List.of());
        e.setAuthorizationRef("  ");
        when(mapper.selectById(1L)).thenReturn(e);
        assertThat(service.isTargetAllowed(1L, 1L, "https://app.test")).isFalse();
    }

    @Test
    void activeWithoutWindowIsDenied() {
        Engagement e = engagement(1L, "active", List.of(Map.of("value", "https://app.test")), List.of());
        e.setWindowStart(null);
        e.setWindowEnd(null);
        when(mapper.selectById(1L)).thenReturn(e);
        assertThat(service.isTargetAllowed(1L, 1L, "https://app.test")).isFalse();
    }

    @Test
    void outsideWindowIsDenied() {
        Engagement e = engagement(1L, "active", List.of(Map.of("value", "https://app.test")), List.of());
        e.setWindowStart(LocalDateTime.now().minusDays(3));
        e.setWindowEnd(LocalDateTime.now().minusDays(1));
        when(mapper.selectById(1L)).thenReturn(e);
        assertThat(service.isTargetAllowed(1L, 1L, "https://app.test")).isFalse();
    }

    @Test
    void excludedHostIsDenied() {
        when(mapper.selectById(1L)).thenReturn(engagement(1L, "active",
                List.of(Map.of("value", "https://app.test"), Map.of("value", "https://api.app.test")),
                List.of(Map.of("value", "https://api.app.test", "reason", "生产"))));

        assertThat(service.isTargetAllowed(1L, 1L, "https://api.app.test/x")).isFalse();
        assertThat(service.isTargetAllowed(1L, 1L, "https://app.test/x")).isTrue();
    }

    @Test
    void subdomainMatchesExcludedParentDomain() {
        when(mapper.selectById(1L)).thenReturn(engagement(1L, "active",
                List.of(Map.of("value", "app.test")),
                List.of(Map.of("value", "pay.app.test"))));

        // pay.app.test 的排除项不应误伤 good.app.test
        assertThat(service.isTargetAllowed(1L, 1L, "https://good.app.test")).isTrue();
        assertThat(service.isTargetAllowed(1L, 1L, "https://pay.app.test")).isFalse();
    }

    @Test
    void emptyTargetsMeansUnrestricted() {
        when(mapper.selectById(1L)).thenReturn(engagement(1L, "active", List.of(), List.of()));
        assertThat(service.isTargetAllowed(1L, 1L, "https://whatever.test")).isTrue();
    }

    @Test
    void hostOutsideTargetsIsDenied() {
        when(mapper.selectById(1L)).thenReturn(engagement(1L, "active",
                List.of(Map.of("value", "https://app.test")), List.of()));
        assertThat(service.isTargetAllowed(1L, 1L, "https://evil.test")).isFalse();
    }

    @Test
    void otherUsersEngagementIsDenied() {
        when(mapper.selectById(1L)).thenReturn(engagement(2L, "active",
                List.of(Map.of("value", "https://app.test")), List.of()));
        assertThat(service.isTargetAllowed(1L, 1L, "https://app.test")).isFalse();
    }

    // ---------------------------------------------------------------- 关闭后只读

    @Test
    void closedEngagementCannotBeUpdated() {
        Engagement closed = engagement(1L, "closed", List.of(), List.of());
        when(mapper.selectById(1L)).thenReturn(closed);

        EngagementDTO dto = new EngagementDTO();
        dto.setId(1L);
        dto.setName("改名");

        assertThatThrownBy(() -> service.update(dto, 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("已关闭");
        verify(mapper, never()).updateById((Engagement) any());
    }

    @Test
    void closeIsIdempotent() {
        Engagement closed = engagement(1L, "closed", List.of(), List.of());
        when(mapper.selectById(1L)).thenReturn(closed);

        assertThat(service.close(1L, 1L).getStatus()).isEqualTo("closed");
        verify(mapper, never()).updateById((Engagement) any());
    }

    @Test
    void windowEndBeforeStartIsRejected() {
        EngagementDTO dto = new EngagementDTO();
        dto.setName("x");
        dto.setWindowStart(LocalDateTime.now());
        dto.setWindowEnd(LocalDateTime.now().minusDays(1));

        assertThatThrownBy(() -> service.create(dto, 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("结束时间");
    }

    @Test
    void activeCreationRequiresAuthorizationAndWindow() {
        EngagementDTO dto = new EngagementDTO();
        dto.setName("x");
        dto.setStatus("active");
        assertThatThrownBy(() -> service.create(dto, 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("授权书编号");

        dto.setAuthorizationRef("AUTH-1");
        assertThatThrownBy(() -> service.create(dto, 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("时间窗口");
    }

    @Test
    void invalidRiskProfileIsRejected() {
        EngagementDTO dto = new EngagementDTO();
        dto.setName("x");
        dto.setRiskProfile("extreme");

        assertThatThrownBy(() -> service.create(dto, 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("riskProfile");
    }

    @Test
    void createDefaultsToDraftAndStandard() {
        EngagementDTO dto = new EngagementDTO();
        dto.setName("  acme  ");

        Engagement saved = service.create(dto, 7L);

        assertThat(saved.getUserId()).isEqualTo(7L);
        assertThat(saved.getName()).isEqualTo("acme");
        assertThat(saved.getStatus()).isEqualTo("draft");
        assertThat(saved.getRiskProfile()).isEqualTo("standard");
        verify(mapper).insert(any(Engagement.class));
    }

    // ---------------------------------------------------------------- 状态机（审计 A2-1/A2-2）

    @Test
    void creatingClosedEngagementIsRejected() {
        EngagementDTO dto = new EngagementDTO();
        dto.setName("acme");
        dto.setStatus("closed");

        assertThatThrownBy(() -> service.create(dto, 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("closed");
        verify(mapper, never()).insert(any(Engagement.class));
    }

    @Test
    void closingViaUpdateIsRejected() {
        when(mapper.selectById(1L)).thenReturn(engagement(1L, "active", List.of(), List.of()));

        EngagementDTO dto = new EngagementDTO();
        dto.setId(1L);
        dto.setName("acme");
        dto.setStatus("closed");

        // 只有 engagement:edit 的人不能借此"关闭"交战，必须走 /close（engagement:close）
        assertThatThrownBy(() -> service.update(dto, 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("close");
        verify(mapper, never()).updateById((Engagement) any());
    }
}
