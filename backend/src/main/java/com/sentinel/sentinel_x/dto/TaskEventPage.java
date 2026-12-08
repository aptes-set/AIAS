package com.sentinel.sentinel_x.dto;

import lombok.Data;

import java.util.List;

@Data
public class TaskEventPage {
    private List<TaskEventView> events;
    private long nextSince;
    private long total;
    private String state;
}
