package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.dto.ScanReportDTO;
import com.sentinel.sentinel_x.dto.ScanReportQueryDTO;
import com.sentinel.sentinel_x.entity.ScanReport;

public interface ScanReportService {
    IPage<ScanReport> getReportPage(ScanReportQueryDTO dto, Long userId);
    void addReport(ScanReportDTO dto, Long userId);
    void deleteReport(Long id, Long userId);

    Long generateReport(Long taskId, Long userId);

    /** B2：该任务是否已有报告（停止任务补结果时作为幂等键，避免重复入库/重复出报告）。 */
    boolean hasReport(Long taskId);

    String getReportContent(Long reportId, Long userId);
    byte[] exportReportPdf(Long reportId, Long userId);
}