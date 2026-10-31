package com.sentinel.sentinel_x.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.dto.KnowledgeContributionRequest;
import com.sentinel.sentinel_x.entity.KnowledgeContribution;
import com.sentinel.sentinel_x.mapper.KnowledgeContributionMapper;
import com.sentinel.sentinel_x.utils.Anonymizer;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/** P2：知识贡献质量评分落库。 */
class KnowledgeContributionServiceImplTest {

    private KnowledgeContributionMapper mapper;
    private KnowledgeContributionServiceImpl service;

    @BeforeEach
    void setUp() {
        mapper = mock(KnowledgeContributionMapper.class);
        Anonymizer anonymizer = mock(Anonymizer.class);
        when(anonymizer.anonymize(any())).thenAnswer(inv -> inv.getArgument(0));
        service = new KnowledgeContributionServiceImpl(
                mapper, mock(AiServiceClient.class), anonymizer,
                mock(BusinessMetrics.class), new ObjectMapper());
    }

    @Test
    void submitStoresQualityScore() {
        KnowledgeContributionRequest.AttackStep s1 = new KnowledgeContributionRequest.AttackStep();
        s1.setStep(1);
        s1.setAction("探测入口");
        KnowledgeContributionRequest.AttackStep s2 = new KnowledgeContributionRequest.AttackStep();
        s2.setStep(2);
        s2.setAction("验证注入");
        KnowledgeContributionRequest.KeyParam p = new KnowledgeContributionRequest.KeyParam();
        p.setName("id");

        KnowledgeContributionRequest req = new KnowledgeContributionRequest();
        req.setVulnType("sqli");
        req.setAttackChain(List.of(s1, s2));
        req.setKeyParams(List.of(p));
        req.setSuccessEvidence("响应差异已确认: 1=1 与 1=2");
        req.setAiAnalysisResult("确认存在 SQL 注入并读取数据");

        KnowledgeContribution saved = service.submit(req, 1L);
        assertThat(saved.getQualityScore()).isNotNull();
        assertThat(saved.getQualityScore()).isBetween(0.8, 1.0);
        assertThat(saved.getStatus()).isEqualTo(KnowledgeContribution.STATUS_PENDING);
        verify(mapper).insert(any(KnowledgeContribution.class));
    }
}
