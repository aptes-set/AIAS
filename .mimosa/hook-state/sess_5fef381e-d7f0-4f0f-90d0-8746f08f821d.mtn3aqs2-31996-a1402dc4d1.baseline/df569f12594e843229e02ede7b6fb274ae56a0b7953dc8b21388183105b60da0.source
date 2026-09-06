package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.ScanReportDTO;
import com.sentinel.sentinel_x.dto.ScanReportQueryDTO;
import com.sentinel.sentinel_x.entity.ScanReport;
import com.sentinel.sentinel_x.service.ScanReportService;
import com.sentinel.sentinel_x.service.UserAccountService;
import jakarta.validation.Valid;
import org.springframework.http.ContentDisposition;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.nio.charset.StandardCharsets;

@RestController
@RequestMapping("/api/reports")
public class ScanReportController {

    private final ScanReportService scanReportService;
    private final UserAccountService userAccountService;

    public ScanReportController(ScanReportService scanReportService, UserAccountService userAccountService) {
        this.scanReportService = scanReportService;
        this.userAccountService = userAccountService;
    }

    @GetMapping
    @RequirePermission("report:list")
    public Result<IPage<ScanReport>> list(ScanReportQueryDTO dto) {
        Long userId = getCurrentUserId();
        return Result.success(scanReportService.getReportPage(dto, userId));
    }

    // 移除原 add 接口，改用 generate
    @PostMapping("/generate/{taskId}")
    public Result<Long> generateReport(@PathVariable Long taskId) {
        Long userId = getCurrentUserId();
        Long reportId = scanReportService.generateReport(taskId, userId);
        return Result.success(reportId);
    }

    @GetMapping("/{id}/content")
    public ResponseEntity<String> getReportContent(@PathVariable Long id) {
        Long userId = getCurrentUserId();
        String content = scanReportService.getReportContent(id, userId);
        return ResponseEntity.ok()
                .contentType(MediaType.TEXT_HTML)
                .body(content);
    }

    @GetMapping("/{id}/download")
    public ResponseEntity<byte[]> downloadReport(@PathVariable Long id) {
        Long userId = getCurrentUserId();
        String content = scanReportService.getReportContent(id, userId);
        byte[] bytes = content.getBytes(StandardCharsets.UTF_8);
        return ResponseEntity.ok()
                .header(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=\"report_" + id + ".html\"")
                .contentType(MediaType.TEXT_HTML)
                .body(bytes);
    }

    @GetMapping("/{id}/pdf")
    public ResponseEntity<byte[]> exportReportPdf(@PathVariable Long id) {
        Long userId = getCurrentUserId();
        byte[] bytes = scanReportService.exportReportPdf(id, userId);
        ContentDisposition disposition = ContentDisposition.attachment()
                .filename("report_" + id + ".pdf", StandardCharsets.UTF_8)
                .build();
        return ResponseEntity.ok()
                .header(HttpHeaders.CONTENT_DISPOSITION, disposition.toString())
                .contentType(MediaType.APPLICATION_PDF)
                .body(bytes);
    }

    @DeleteMapping("/{id}")
    @RequirePermission("report:delete")
    public Result<String> delete(@PathVariable Long id) {
        Long userId = getCurrentUserId();
        scanReportService.deleteReport(id, userId);
        return Result.success("删除成功");
    }

    private Long getCurrentUserId() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        String username = authentication.getName();
        return userAccountService.getUserIdByUsername(username);
    }
}