package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.ReportTemplateDTO;
import com.sentinel.sentinel_x.entity.ReportTemplate;
import com.sentinel.sentinel_x.service.ReportTemplateService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api/report-templates")
public class ReportTemplateController {

    private final ReportTemplateService reportTemplateService;

    public ReportTemplateController(ReportTemplateService reportTemplateService) {
        this.reportTemplateService = reportTemplateService;
    }

    @GetMapping
    @RequirePermission("report:list")
    public Result<List<ReportTemplate>> list() {
        return Result.success(reportTemplateService.listTemplates());
    }

    @PostMapping
    @RequirePermission("report:template")
    public Result<String> add(@Valid @RequestBody ReportTemplateDTO dto) {
        reportTemplateService.addTemplate(dto);
        return Result.success("新增成功");
    }

    @PutMapping
    @RequirePermission("report:template")
    public Result<String> update(@Valid @RequestBody ReportTemplateDTO dto) {
        reportTemplateService.updateTemplate(dto);
        return Result.success("修改成功");
    }

    @PutMapping("/{id}/default")
    @RequirePermission("report:template")
    public Result<String> setDefault(@PathVariable Long id) {
        reportTemplateService.setDefaultTemplate(id);
        return Result.success("设置成功");
    }

    @DeleteMapping("/{id}")
    @RequirePermission("report:template")
    public Result<String> delete(@PathVariable Long id) {
        reportTemplateService.deleteTemplate(id);
        return Result.success("删除成功");
    }
}
