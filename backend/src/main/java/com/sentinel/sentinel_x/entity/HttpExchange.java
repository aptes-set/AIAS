package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import java.time.LocalDateTime;

@Data
@TableName("http_exchange")
public class HttpExchange {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long taskId;
    private Long userId;
    private String sessionId;
    private String label;
    private String method;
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
    private String tags;
    private String tlsInfo;
    private String artifactPath;
    private String consoleLog;
    private String source;
    private Integer bodyTruncated;
    private Integer bodyOmitted;
    private LocalDateTime createTime;
}