package com.sentinel.sentinel_x.dto;

import lombok.Data;

/**
 * 画像 upsert 入参（6.0 阶段 0 · 0.1）
 * 不包含 id/userId/createTime/updateTime/version，由 service 维护
 */
@Data
public class TargetProfileDTO {
    private String targetUrl;
    private String targetHash;
    private Object techStack;
    private Object versions;
    private Object endpoints;
    private Object authFlow;
    private Object businessFlows;
    private Object wafFingerprint;
    private Object middleware;
    private Object dataFlow;
    private Object findingsSummary;
    private Integer reconRounds;
}