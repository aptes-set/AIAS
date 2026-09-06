package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.dto.ScanTaskCreateDTO;
import com.sentinel.sentinel_x.dto.ScanTaskQueryDTO;
import com.sentinel.sentinel_x.entity.ScanTask;

public interface ScanTaskService {
    /**
     * 创建扫描任务并发送到消息队列
     */
    Long createTask(ScanTaskCreateDTO dto, Long userId);

    /**
     * 分页查询当前用户的任务列表
     */
    IPage<ScanTask> getTaskPage(ScanTaskQueryDTO dto, Long userId);

    /**
     * 根据任务ID查询任务详情（需校验数据权限）
     */
    ScanTask getTaskDetail(Long taskId, Long userId);

    /**
     * 更新任务状态（内部调用，也可供外部使用）
     */
    void updateTaskStatus(Long taskId, String status, String errorMsg);

    /**
     * 更新任务状态和结果（内部调用）
     */
    void updateTaskStatusAndResult(Long taskId, String status, String errorMsg, String resultJson);

    /**
     * 更新任务实时进度并合并引擎推送的增量结果（仅对 RUNNING 中的任务生效）
     *
     * @param progress    进度百分比 0-100，可为 null 表示仅合并结果
     * @param payloadJson 引擎推送的增量结果 JSON（如 {"subdomains":[...]} 或 {"asset":{...}}），可为 null
     */
    void updateTaskProgress(Long taskId, Integer progress, String payloadJson);

    /**
    * 删除任务
     */
    void deleteTask(Long taskId, Long userId);
    /**
     * 停止任务：发送停止指令并将任务状态标记为 STOPPED
     */
    void stopTask(Long taskId, Long userId);

    /**
     * 最近扫描任务的 AI 五维分析摘要（模块六：扫描任务自动分析历史）。
     * 从任务 resultJson 的 evidence 键提取五维结果概要，并附带该任务产出的漏洞 ID。
     */
    java.util.List<java.util.Map<String, Object>> recentAiAnalysis(Long userId, int limit);
}