package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.Size;
import lombok.Data;

import java.util.List;

/**
 * 开发者思维匹配请求（模块一）：vulnId 提供时校验漏洞归属；
 * 三类线索至少一项非空（AI 中台侧同样校验）。
 */
@Data
public class AiDevMindsetRequest {

    /** 关联漏洞（可选，传入时做归属校验） */
    private Long vulnId;

    @Size(max = 50, message = "代码特征最多 50 条")
    private List<String> codeFeatures;

    @Size(max = 50, message = "API 模式最多 50 条")
    private List<String> apiPatterns;

    @Size(max = 30, message = "框架线索最多 30 条")
    private List<String> frameworkHints;
}
