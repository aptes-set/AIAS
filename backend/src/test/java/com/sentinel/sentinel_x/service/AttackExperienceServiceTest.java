package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.entity.AttackExperience;
import com.sentinel.sentinel_x.mapper.AttackExperienceMapper;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

/** P6：攻防经验效果评分。 */
class AttackExperienceServiceTest {

    @Test
    void scoreComputesEffectivenessAndCost() {
        AttackExperienceMapper mapper = mock(AttackExperienceMapper.class);
        when(mapper.selectList(any())).thenReturn(List.of(
                row("success", 100, 10), row("partial", 200, 20), row("failed", 300, 30)));
        AttackExperienceService service = new AttackExperienceService(mapper);

        Map<String, Object> score = service.score("idor", "spring");
        assertThat(score.get("total")).isEqualTo(3);
        assertThat(score.get("success")).isEqualTo(1);
        assertThat(score.get("partial")).isEqualTo(1);
        assertThat(score.get("failed")).isEqualTo(1);
        assertThat((Double) score.get("effectiveness")).isEqualTo(0.5);
        assertThat(score.get("avgElapsedMs")).isEqualTo(200L);
        assertThat(score.get("avgTokens")).isEqualTo(20L);
    }

    private AttackExperience row(String result, int elapsed, int tokens) {
        AttackExperience row = new AttackExperience();
        row.setAttackPatternId("idor");
        row.setResult(result);
        row.setElapsedMs(elapsed);
        row.setTokenSpent(tokens);
        return row;
    }
}
