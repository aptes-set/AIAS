package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("vuln_evidence")
public class VulnEvidence {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long vulnId;
    private String evidenceType;
    private String content;
    private LocalDateTime createTime;
}