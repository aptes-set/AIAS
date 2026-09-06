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
    String getReportContent(Long reportId, Long userId);
    byte[] exportReportPdf(Long reportId, Long userId);
}