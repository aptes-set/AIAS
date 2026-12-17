package com.sentinel.sentinel_x.dto;

import lombok.Data;

import java.util.Map;

/** User-provided authorization metadata for an existing task. */
@Data
public class TaskAuthorizationUpdateRequest {
    private String authorizationRef;
    private Long engagementId;
    private Map<String, Object> scope;
}
