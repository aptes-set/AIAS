package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import lombok.Data;

import java.util.Map;

/**
 * AI 自主渗透任务的创建入参（内部接口，ai-platform 调用）。
 *
 * 与 ScanTaskCreateDTO 的区别：本 DTO 不触发 MQ 下发，不要求扫描引擎在线——
 * 扫描动作由 AI 侧自己完成，backend 只负责分配一个 scan_task.id 作为任务主键。
 */
@Data
public class AgentTaskCreateDTO {

    /** 可空；为空时服务端生成 ai_pentest-<target>-<timestamp> */
    private String taskName;

    @NotBlank(message = "扫描目标不能为空")
    private String target;

    /** 默认 ai_pentest；不要与引擎支持的 scan_type 混用 */
    private String scanType;

    /** sandbox | real；为空按 sandbox 处理 */
    private String assetType;

    /** assetType=real 时必填 */
    private String authorizationRef;

    /** 透传的附加选项（会与 {"source":"ai_agent"} 合并） */
    private Map<String, Object> options;
}
