package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import lombok.Data;
import java.util.Map;

@Data
public class AiSessionDTO {
    @NotBlank(message = "sessionId 必填")
    private String sessionId;
    private String label;
    private String roleTag;
    private String username;
    private String password;
    private String loginUrl;
    private Map<String, Object> loginPayload;
    private Map<String, String> cookies;
    private Map<String, String> headers;
    private Boolean autoLogin;
}
