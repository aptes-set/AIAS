package com.sentinel.sentinel_x.dto;

import lombok.Data;

import java.time.LocalDateTime;

@Data
public class TaskEventView {
    private Long seq;
    private String type;
    private String payload;
    private LocalDateTime createdAt;
}
