package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.entity.VulnEvidence;
import com.sentinel.sentinel_x.mapper.VulnEvidenceMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * VulnEvidenceServiceImpl.replaceAiAnalysisEvidence 单元测试：
 * 验证重新分析时按 source_evidence_id 精确替换旧 AI 分析记录，且不误删解析失败/不匹配的记录。
 */
class VulnEvidenceServiceImplTest {

    private VulnEvidenceMapper mapper;
    private VulnEvidenceServiceImpl service;

    @BeforeEach
    void setUp() {
        mapper = mock(VulnEvidenceMapper.class);
        service = new VulnEvidenceServiceImpl(mapper);
    }

    private VulnEvidence aiEvidence(long id, String content) {
        VulnEvidence ev = new VulnEvidence();
        ev.setId(id);
        ev.setVulnId(10L);
        ev.setEvidenceType("AI_ANALYSIS");
        ev.setContent(content);
        return ev;
    }

    @Test
    void replacesOnlyMatchingSourceEvidence() {
        when(mapper.selectList(any())).thenReturn(List.of(
                aiEvidence(1, "{\"risk_type\":\"idor\",\"source_evidence_id\":100}"),
                aiEvidence(2, "{\"risk_type\":\"other\",\"source_evidence_id\":999}"),   // 其他来源，不删
                aiEvidence(3, "非 JSON 历史数据")                                        // 解析失败，不删
        ));

        int replaced = service.replaceAiAnalysisEvidence(10L, 100L, "{\"risk_type\":\"idor\",\"confidence\":0.9}");

        assertThat(replaced).isEqualTo(1);
        verify(mapper, times(1)).deleteById(1L);
        verify(mapper, never()).deleteById(2L);
        verify(mapper, never()).deleteById(3L);

        // 新记录以 AI_ANALYSIS 类型写入
        ArgumentCaptor<VulnEvidence> insertCaptor = ArgumentCaptor.forClass(VulnEvidence.class);
        verify(mapper, times(1)).insert(insertCaptor.capture());
        assertThat(insertCaptor.getValue().getEvidenceType()).isEqualTo("AI_ANALYSIS");
        assertThat(insertCaptor.getValue().getContent()).contains("idor");
        assertThat(insertCaptor.getValue().getVulnId()).isEqualTo(10L);
    }

    @Test
    void blankContentIsNoop() {
        int replaced = service.replaceAiAnalysisEvidence(10L, 100L, "  ");
        assertThat(replaced).isZero();
        verify(mapper, never()).insert(any(VulnEvidence.class));
        verify(mapper, never()).deleteById(anyLong());
    }

    @Test
    void firstAnalysisInsertsWithoutReplacement() {
        when(mapper.selectList(any())).thenReturn(List.of());
        int replaced = service.replaceAiAnalysisEvidence(10L, 100L, "{\"risk_type\":\"idor\"}");
        assertThat(replaced).isZero();
        verify(mapper, times(1)).insert(any(VulnEvidence.class));
        verify(mapper, never()).deleteById(anyLong());
    }

    @Test
    void cryptoAuditSubTypeDoesNotReplaceJsDeepRecord() {
        // 同一来源证据同时存在 js_deep 与 crypto_audit 两类 AI 证据：重新审计只替换 crypto_audit
        when(mapper.selectList(any())).thenReturn(List.of(
                aiEvidence(1, "{\"source_evidence_id\":100,\"sub_type\":\"js_deep\"}"),
                aiEvidence(2, "{\"source_evidence_id\":100,\"sub_type\":\"crypto_audit\"}")
        ));

        service.replaceAiAnalysisEvidence(10L, 100L, "{\"sub_type\":\"crypto_audit\"}", "crypto_audit");

        verify(mapper, never()).deleteById(1L);   // js_deep 保留
        verify(mapper, times(1)).deleteById(2L);  // 仅替换 crypto_audit
    }

    @Test
    void legacyRecordWithoutSubTypeTreatedAsJsDeep() {
        // 历史记录无 sub_type 字段 → 视为 js_deep；crypto_audit 替换不应误删
        when(mapper.selectList(any())).thenReturn(List.of(
                aiEvidence(1, "{\"source_evidence_id\":100}")
        ));

        service.replaceAiAnalysisEvidence(10L, 100L, "{\"sub_type\":\"crypto_audit\"}", "crypto_audit");

        verify(mapper, never()).deleteById(1L);
        verify(mapper, times(1)).insert(any(VulnEvidence.class));
    }

    @Test
    void threeArgOverloadDefaultsToJsDeepSubType() {
        when(mapper.selectList(any())).thenReturn(List.of(
                aiEvidence(1, "{\"source_evidence_id\":100,\"sub_type\":\"crypto_audit\"}"),
                aiEvidence(2, "{\"source_evidence_id\":100}")  // 无 sub_type → js_deep
        ));

        int replaced = service.replaceAiAnalysisEvidence(10L, 100L, "{\"sub_type\":\"js_deep\"}", "js_deep");

        // 三参重载默认 js_deep：仅替换无 sub_type 的历史记录
        verify(mapper, never()).deleteById(1L);
        verify(mapper, times(1)).deleteById(2L);
        assertThat(replaced).isEqualTo(1);
    }
}
