package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

/**
 * AI 知识库检索请求（/api/ai/search）：登录用户可用，知识库为平台级公共资源。
 */
public class AiSearchRequest {

    @NotBlank(message = "检索内容不能为空")
    @Size(max = 1000, message = "检索内容不能超过 1000 字符")
    private String query;

    @Min(value = 1, message = "top_k 最小为 1")
    @Max(value = 20, message = "top_k 最大为 20")
    private Integer topK = 5;

    public String getQuery() {
        return query;
    }

    public void setQuery(String query) {
        this.query = query;
    }

    public Integer getTopK() {
        return topK;
    }

    public void setTopK(Integer topK) {
        this.topK = topK;
    }
}
