package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

import java.util.List;

/**
 * AI 问答请求（/api/ai/chat）：仅已登录用户可调用，
 * 多轮历史由前端裁剪为最近若干轮，后端透传给 AI 服务。
 */
public class AiChatRequest {

    @NotBlank(message = "问题不能为空")
    @Size(max = 4000, message = "问题长度不能超过 4000 字符")
    private String question;

    /** 可选历史对话 [{"role":"user"|"assistant","content":"..."}] */
    private List<HistoryItem> history;

    /** 商业化模型选择（可选）：提供方 openai/deepseek/qwen/claude/local */
    @Size(max = 32, message = "provider 长度不能超过 32 字符")
    private String provider;

    /** 商业化模型选择（可选）：模型标识，缺省用提供方默认模型 */
    @Size(max = 64, message = "model 长度不能超过 64 字符")
    private String model;

    public String getProvider() {
        return provider;
    }

    public void setProvider(String provider) {
        this.provider = provider;
    }

    public String getModel() {
        return model;
    }

    public void setModel(String model) {
        this.model = model;
    }

    public static class HistoryItem {
        private String role;
        private String content;

        public String getRole() {
            return role;
        }

        public void setRole(String role) {
            this.role = role;
        }

        public String getContent() {
            return content;
        }

        public void setContent(String content) {
            this.content = content;
        }
    }

    public String getQuestion() {
        return question;
    }

    public void setQuestion(String question) {
        this.question = question;
    }

    public List<HistoryItem> getHistory() {
        return history;
    }

    public void setHistory(List<HistoryItem> history) {
        this.history = history;
    }
}
