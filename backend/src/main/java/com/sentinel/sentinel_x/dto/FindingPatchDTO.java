package com.sentinel.sentinel_x.dto;

import lombok.Data;

@Data
public class FindingPatchDTO {
    private String severity;
    private Double confidence;
    private String title;
    private String description;
    private Object attackChain;
    private Object evidenceIds;
    private String pocCurl;
    private String fixSuggestion;
    private Object referenceUrls;
    private String injectionPoint;
}