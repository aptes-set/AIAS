package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.Size;
import lombok.Data;

import java.util.List;
import java.util.Map;

/**
 * 数据流推理请求（模块三）：数据流图（节点/请求边）+ extract-keywords 输出的关键词。
 */
@Data
public class AiAnalyzeDataflowRequest {

    /** 关联漏洞（可选，传入时做归属校验） */
    private Long vulnId;

    @Size(max = 500, message = "页面节点最多 500 个")
    private List<Map<String, Object>> nodes;

    @Size(max = 300, message = "请求边最多 300 条")
    private List<Map<String, Object>> requests;

    @Size(max = 300, message = "关键词最多 300 条")
    private List<Map<String, Object>> keywords;
}
