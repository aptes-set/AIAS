package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import com.baomidou.mybatisplus.extension.handlers.JacksonTypeHandler;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName(value = "finding", autoResultMap = true)
public class Finding {

    @TableId(type = IdType.AUTO)
    private Long id;

    private Long taskId;
    private Long userId;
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

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object attackChain;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object evidenceIds;

    private String pocCurl;
    private String fixSuggestion;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object referenceUrls;

    private String fingerprint;
    private String status;
    private String verifiedBy;

    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}