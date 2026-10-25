package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;
import java.util.List;

@Data
public class HttpExchangeDTO {
    private Long userId;
    @NotNull(message = "taskId 必填")
    private Long taskId;
    private String sessionId;
    private String label;
    @NotBlank(message = "method 必填")
    private String method;
    @NotBlank(message = "url 必填")
    private String url;
    private String requestHeaders;
    private String requestCookies;
    private String requestBody;
    private Integer responseStatus;
    private String responseHeaders;
    private String responseBody;
    private String bodyHash;
    private Integer elapsedMs;
    private String error;
    private String tlsInfo;
    private String artifactPath;
    private String consoleLog;
    private List<String> tags;
    private String source;
    private Integer bodyTruncated;
    private Integer bodyOmitted;
}