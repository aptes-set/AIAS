package com.sentinel.sentinel_x.service;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

/**
 * 五维研判体系业务指标（模块七监控）：首个接入 Micrometer 的业务计数器，
 * 经 /actuator/prometheus 暴露，Prometheus 抓取配置见 prometheus/prometheus.yml。
 *
 * 指标清单（与 AI 中台 /metrics 侧指标互补，避免双端重复计数）：
 * - expert_signal_count          人工研判信号数量（后端记录新增数）
 * - knowledge_contribution_count 知识贡献提交次数（后端记录提交数）
 */
@Component
public class BusinessMetrics {

    private static final Logger log = LoggerFactory.getLogger(BusinessMetrics.class);

    private final Counter expertSignalCount;
    private final Counter knowledgeContributionCount;

    public BusinessMetrics(MeterRegistry registry) {
        this.expertSignalCount = Counter.builder("expert_signal_count")
                .description("人工研判信号数量（模块二）")
                .register(registry);
        this.knowledgeContributionCount = Counter.builder("knowledge_contribution_count")
                .description("知识贡献提交次数（模块五）")
                .register(registry);
        log.info("五维研判业务指标注册完成：expert_signal_count / knowledge_contribution_count");
    }

    /** 记录一条人工研判信号。 */
    public void countExpertSignal() {
        expertSignalCount.increment();
    }

    /** 记录一次知识贡献提交。 */
    public void countKnowledgeContribution() {
        knowledgeContributionCount.increment();
    }
}
