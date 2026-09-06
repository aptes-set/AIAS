package com.sentinel.sentinel_x.utils;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.entity.VulnEvidence;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * JS 分析证据（evidence_type='JS_ANALYSIS'）解析器。
 *
 * 证据 content 支持两种格式：
 * 1. JSON：{"file": "app.js", "line": 42, "snippet": "...", "callChain": ["a()","b()"], "summary": "..."}
 * 2. 纯文本：按原样放入 snippet，文件路径/行号未知。
 *
 * 该结构为业务逻辑分析的基础版展示预留，未来 AI 中台可在 items 之上扩展
 * 更细粒度的 AST/调用图数据，而无需改动接口契约。
 */
public final class JsAnalysisParser {

    private static final ObjectMapper OBJECT_MAPPER = new ObjectMapper();

    private JsAnalysisParser() {
    }

    public static Map<String, Object> parse(VulnEvidence evidence) {
        Map<String, Object> item = new LinkedHashMap<>();
        item.put("evidenceId", evidence.getId());
        item.put("evidenceType", evidence.getEvidenceType());
        item.put("createTime", evidence.getCreateTime());

        String content = evidence.getContent();
        JsonNode node = tryParseJson(content);
        if (node != null && node.isObject()) {
            item.put("file", textOrNull(node, "file"));
            item.put("line", node.hasNonNull("line") ? node.get("line").asInt() : null);
            item.put("snippet", textOrNull(node, "snippet"));
            item.put("summary", textOrNull(node, "summary"));
            item.put("callChain", toStringList(node.get("callChain")));
            item.put("raw", content);
        } else {
            item.put("file", null);
            item.put("line", null);
            item.put("snippet", content);
            item.put("summary", null);
            item.put("callChain", new ArrayList<>());
            item.put("raw", content);
        }
        return item;
    }

    private static JsonNode tryParseJson(String content) {
        if (content == null || content.isBlank()) {
            return null;
        }
        String trimmed = content.trim();
        if (!trimmed.startsWith("{")) {
            return null;
        }
        try {
            return OBJECT_MAPPER.readTree(trimmed);
        } catch (Exception e) {
            return null;
        }
    }

    private static String textOrNull(JsonNode node, String field) {
        return node.hasNonNull(field) ? node.get(field).asText() : null;
    }

    private static List<String> toStringList(JsonNode arrayNode) {
        List<String> list = new ArrayList<>();
        if (arrayNode != null && arrayNode.isArray()) {
            arrayNode.forEach(n -> list.add(n.asText()));
        }
        return list;
    }
}
