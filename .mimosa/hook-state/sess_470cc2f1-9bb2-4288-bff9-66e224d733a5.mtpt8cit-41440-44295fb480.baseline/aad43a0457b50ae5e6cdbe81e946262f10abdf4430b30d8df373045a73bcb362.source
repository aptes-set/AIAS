package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.Size;

import java.util.List;

/**
 * AI 授权渗透研判请求（/api/ai/assess-authz，模块十一）与
 * 多源证据融合请求（/api/ai/fuse-evidence，模块十一）共用载体。
 *
 * 响应捕获（authzResponse/anonResponse）兼容 {status_code, body} 结构或纯字符串，
 * 由 AI 服务侧归一化处理；本控制器仅做类型与大小约束。
 */
public class AiAssessAuthzRequest {

    @Size(max = 2048, message = "URL 不能超过 2048 字符")
    private String url;

    @Size(max = 16, message = "HTTP 方法不能超过 16 字符")
    private String method;

    /** 授权会话响应捕获：{status_code, body} 或字符串 */
    private Object authzResponse;

    /** 匿名会话响应捕获：{status_code, body} 或字符串 */
    private Object anonResponse;

    /** 证据列表（fuse-evidence 使用） */
    private List<EvidenceItem> evidenceList;

    public static class EvidenceItem {
        @Size(max = 32)
        private String type;

        @Size(max = 4000)
        private String data;

        private Double confidence;

        public String getType() {
            return type;
        }

        public void setType(String type) {
            this.type = type;
        }

        public String getData() {
            return data;
        }

        public void setData(String data) {
            this.data = data;
        }

        public Double getConfidence() {
            return confidence;
        }

        public void setConfidence(Double confidence) {
            this.confidence = confidence;
        }
    }

    public String getUrl() {
        return url;
    }

    public void setUrl(String url) {
        this.url = url;
    }

    public String getMethod() {
        return method;
    }

    public void setMethod(String method) {
        this.method = method;
    }

    public Object getAuthzResponse() {
        return authzResponse;
    }

    public void setAuthzResponse(Object authzResponse) {
        this.authzResponse = authzResponse;
    }

    public Object getAnonResponse() {
        return anonResponse;
    }

    public void setAnonResponse(Object anonResponse) {
        this.anonResponse = anonResponse;
    }

    public List<EvidenceItem> getEvidenceList() {
        return evidenceList;
    }

    public void setEvidenceList(List<EvidenceItem> evidenceList) {
        this.evidenceList = evidenceList;
    }
}
