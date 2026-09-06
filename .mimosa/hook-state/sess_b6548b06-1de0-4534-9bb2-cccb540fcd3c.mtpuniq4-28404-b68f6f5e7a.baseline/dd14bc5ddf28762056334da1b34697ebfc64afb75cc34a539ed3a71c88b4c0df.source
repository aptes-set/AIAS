package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

import java.util.List;
import java.util.Map;

/**
 * 心理学研判请求（模块四）：
 * - detect-ai-code：单段代码检测；
 * - analyze-developer-psychology：代码片段集合 + 仓库元数据画像。
 */
@Data
public class AiDetectAiCodeRequest {

    /** 关联漏洞（可选，传入时做归属校验） */
    private Long vulnId;

    @NotBlank(message = "代码片段不能为空")
    @Size(max = 50000, message = "代码片段过长")
    private String codeSnippet;
}
