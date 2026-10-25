package com.sentinel.sentinel_x.dto;

import lombok.Data;

@Data
public class FindingCreateDTO {
    private String intentId;
    private Long reportId;
    private String vulnType;
    private String severity;
    private Double confidence;
    private String locationUrl;
    private String locationMethod;
    private String locationParam;
    private String injectionPoint;
    private String title;
    private String description;
    private Object attackChain;
    private Object evidenceIds;
    private String pocCurl;
    private String fixSuggestion;
    private Object referenceUrls;
    private String fingerprint;
}