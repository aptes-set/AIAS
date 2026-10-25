package com.sentinel.sentinel_x.dto;

import lombok.Data;

@Data
public class FindingTransitionDTO {
    private String fromStatus;
    private String toStatus;
    private String verifiedBy;
}