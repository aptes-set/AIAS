package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.Size;
import lombok.Data;

import java.util.List;
import java.util.Map;

/** 开发者心理学画像请求（模块四）：人工代码片段集合 + 仓库元数据。 */
@Data
public class AiPsychologyRequest {

    /** 关联漏洞（可选，传入时做归属校验） */
    private Long vulnId;

    @NotEmpty(message = "代码片段集合不能为空")
    @Size(max = 50, message = "代码片段最多 50 段")
    private List<String> codeSnippets;

    /** 仓库元数据：test_ratio / hotfix_ratio / commit_stability / commit_frequency 等 */
    private Map<String, Object> repoMetadata;
}
