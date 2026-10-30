package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import com.baomidou.mybatisplus.extension.handlers.JacksonTypeHandler;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 交战（Engagement）：一次授权测试的边界。
 *
 * <p>P1 地基：授权书、ROE、范围、排除项、时间窗、风险画像、数据策略。
 * 任务通过 {@code scan_task.engagement_id} 挂到交战上，报告引用授权快照。</p>
 *
 * <p>对应 {@code migration/V9__p1_engagement_approval.sql} 的 engagement 表。</p>
 */
@Data
@TableName(value = "engagement", autoResultMap = true)
public class Engagement {

    @TableId(type = IdType.AUTO)
    private Long id;

    private Long userId;
    private String name;

    /** 授权书编号/客户联系人；真实资产任务建议必填（报告会引用快照） */
    private String authorizationRef;

    /** 交战规则：read_only / no_bruteforce / no_dos / rate_limit_rps / allowed_hours ... */
    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object roe;

    /** 范围内目标：[{type,value,in_scope}] */
    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object targets;

    /** 排除项：[{type,value,reason}] */
    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object exclusions;

    private LocalDateTime windowStart;
    private LocalDateTime windowEnd;

    /** standard | deep | aggressive | custom（DB CHECK: ck_eng_risk） */
    private String riskProfile;

    /** 数据策略：证据保留天数、凭据保留天数、脱敏规则 */
    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object dataPolicy;

    /** draft | active | paused | closed（DB CHECK: ck_eng_status） */
    private String status;

    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
