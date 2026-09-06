package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.Size;
import lombok.Data;

import java.util.List;
import java.util.Map;

/**
 * 数据流关键词提取请求（模块三）：捕获请求列表由前端从漏洞证据组装，
 * 或直接引用引擎 dataflow_capture 输出。
 */
@Data
public class AiExtractKeywordsRequest {

    /** 关联漏洞（可选，传入时做归属校验） */
    private Long vulnId;

    @Size(max = 200000, message = "页面 HTML 过长")
    private String pageHtml;

    @Size(max = 30, message = "JS 片段最多 30 段")
    private List<String> jsSnippets;

    @Size(max = 300, message = "捕获请求最多 300 条")
    private List<Map<String, Object>> requests;
}
