package com.sentinel.sentinel_x.dto;

import lombok.Data;

import java.util.Map;

@Data
public class TaskResumeRequest {
    private String type = "user";
    private Map<String, Object> payload;
}
