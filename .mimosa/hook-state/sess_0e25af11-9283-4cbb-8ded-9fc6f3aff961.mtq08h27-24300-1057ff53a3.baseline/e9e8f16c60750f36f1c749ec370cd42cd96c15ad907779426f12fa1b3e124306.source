package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 人工研判记录（模块二）：安全研究员的人工研判过程结构化存储，
 * attackChain / keyParams / keyEvidence / aiSignal 均为 JSON 文本列。
 * 提交后由后端异步调用 AI 中台 /api/v1/convert-expert-signal 生成训练信号回写 aiSignal。
 */
@Data
@TableName("expert_analysis")
public class ExpertAnalysis {

    /** 结论：已确认 */
    public static final String CONCLUSION_CONFIRMED = "confirmed";
    /** 结论：疑似 */
    public static final String CONCLUSION_SUSPECTED = "suspected";
    /** 结论：误报 */
    public static final String CONCLUSION_FALSE_POSITIVE = "false_positive";

    @TableId(type = IdType.AUTO)
    private Long id;
    /** 归属用户 */
    private Long userId;
    /** 关联漏洞（可选，用于漏洞详情页展示） */
    private Long vulnId;
    /** 漏洞类型（idor/privilege_escalation/logic_bypass...） */
    private String vulnType;
    /** 脱敏后的目标路径 */
    private String targetUrl;
    /** 攻击链路（JSON 数组：step/action/result） */
    private String attackChain;
    /** 关键参数标注（JSON 数组：name/type/risk） */
    private String keyParams;
    /** 关键证据（JSON 数组：type/description） */
    private String keyEvidence;
    /** 结论：confirmed/suspected/false_positive */
    private String conclusion;
    /** 人工补充说明 */
    private String expertNotes;
    /** AI 训练信号（异步调用 AI 中台 convert-expert-signal 回写） */
    private String aiSignal;
    /** 人工研判引用的 AI 自动分析结论快照（JSON，来自 vuln_evidence 的 AI_* 证据） */
    private String aiReference;
    /** 人工结论与 AI 结论不一致：1 是 / 0 否（差异记录，作为后续优化依据） */
    private Integer aiDiff;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
