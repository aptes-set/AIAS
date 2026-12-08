package com.sentinel.sentinel_x.dto;

import lombok.Data;

@Data
public class TaskStopRequest {
    private String reason = "user requested";
}
