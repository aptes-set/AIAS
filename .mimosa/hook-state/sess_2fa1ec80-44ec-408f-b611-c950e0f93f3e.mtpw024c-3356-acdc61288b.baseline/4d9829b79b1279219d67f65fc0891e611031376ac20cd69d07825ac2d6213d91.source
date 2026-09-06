package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.VulnImportDTO;
import com.sentinel.sentinel_x.dto.VulnerabilityDTO;
import com.sentinel.sentinel_x.dto.VulnerabilityQueryDTO;
import com.sentinel.sentinel_x.dto.VulnerabilityStatusDTO;
import com.sentinel.sentinel_x.entity.VulnEvidence;
import com.sentinel.sentinel_x.entity.Vulnerability;
import com.sentinel.sentinel_x.mapper.VulnerabilityMapper;
import com.sentinel.sentinel_x.service.EvidenceGraphService;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.service.VulnEvidenceService;
import com.sentinel.sentinel_x.service.VulnerabilityService;
import com.sentinel.sentinel_x.utils.JsAnalysisParser;
import jakarta.validation.Valid;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/vulns")
public class VulnerabilityController {

    private final VulnerabilityService vulnerabilityService;
    private final UserAccountService userAccountService;
    private final VulnEvidenceService vulnEvidenceService;
    private final EvidenceGraphService evidenceGraphService;
    private final VulnerabilityMapper vulnerabilityMapper;

    public VulnerabilityController(VulnerabilityService vulnerabilityService, UserAccountService userAccountService, VulnEvidenceService vulnEvidenceService, EvidenceGraphService evidenceGraphService, VulnerabilityMapper vulnerabilityMapper) {
        this.vulnerabilityService = vulnerabilityService;
        this.userAccountService = userAccountService;
        this.vulnEvidenceService = vulnEvidenceService;
        this.evidenceGraphService = evidenceGraphService;
        this.vulnerabilityMapper = vulnerabilityMapper;
    }

    @GetMapping
    @RequirePermission("vuln:list")
    public Result<IPage<Vulnerability>> list(VulnerabilityQueryDTO dto) {
        Long userId = getCurrentUserId();
        return Result.success(vulnerabilityService.getVulnerabilityPage(dto, userId));
    }

    @PostMapping
    @RequirePermission("vuln:add")
    public Result<String> add(@Valid @RequestBody VulnerabilityDTO dto) {
        Long userId = getCurrentUserId();
        vulnerabilityService.addVulnerability(dto, userId);
        return Result.success("新增成功");
    }

    @PutMapping
    @RequirePermission("vuln:edit")
    public Result<String> update(@Valid @RequestBody VulnerabilityDTO dto) {
        Long userId = getCurrentUserId();
        vulnerabilityService.updateVulnerability(dto, userId);
        return Result.success("修改成功");
    }

    @PutMapping("/status")
    @RequirePermission("vuln:status")
    public Result<String> updateStatus(@Valid @RequestBody VulnerabilityStatusDTO dto) {
        Long userId = getCurrentUserId();
        vulnerabilityService.updateStatus(dto, userId);
        return Result.success("状态更新成功");
    }

    @DeleteMapping("/{id}")
    @RequirePermission("vuln:delete")
    public Result<String> delete(@PathVariable Long id) {
        Long userId = getCurrentUserId();
        vulnerabilityService.deleteVulnerability(id, userId);
        return Result.success("删除成功");
    }

    @DeleteMapping("/batch")
    @RequirePermission("vuln:delete")
    public Result<Integer> deleteBatch(@RequestBody List<Long> ids) {
        Long userId = getCurrentUserId();
        int deleted = vulnerabilityService.deleteVulnerabilities(ids, userId);
        return Result.success(deleted);
    }

    @PostMapping("/import")
    public Result<Integer> importVulns(@Valid @RequestBody VulnImportDTO dto) {
        Long userId = getCurrentUserId();
        int imported = vulnerabilityService.importVulns(dto, userId);
        return Result.success(imported);
    }
    /**
     * 漏洞单条详情（供 AI 助手"扫描任务分析历史"按漏洞 ID 跳转打开详情弹窗）。
     * 仅返回漏洞归属人自己的记录，防止越权读取。
     */
    @GetMapping("/{id}")
    public Result<Vulnerability> getDetail(@PathVariable Long id) {
        requireOwnedVuln(id);
        return Result.success(vulnerabilityMapper.selectById(id));
    }

    @GetMapping("/{id}/evidence")
    public Result<List<VulnEvidence>> getEvidence(@PathVariable Long id) {
        requireOwnedVuln(id);
        return Result.success(vulnEvidenceService.getEvidenceByVulnId(id));
    }

    /**
     * 全链路证据溯源图谱：漏洞-资产-证据的节点边结构，前端可视化渲染。
     * 支持节点数量上限与分页参数：limit（最大证据节点数，默认 200）、page、pageSize。
     */
    @GetMapping("/{id}/evidence-graph")
    public Result<Map<String, Object>> getEvidenceGraph(@PathVariable Long id,
                                                        @RequestParam(required = false) Integer limit,
                                                        @RequestParam(required = false, defaultValue = "1") Integer page,
                                                        @RequestParam(required = false) Integer pageSize) {
        Long userId = getCurrentUserId();
        Map<String, Object> graph = evidenceGraphService.buildGraph(id, userId, limit, page, pageSize);
        if (graph == null) {
            return Result.error(30001, "漏洞不存在或无权限查看");
        }
        return Result.success(graph);
    }

    /**
     * 业务逻辑分析（基础版，为未来 AI 中台预留数据结构）：
     * 返回该漏洞关联的 JS 分析证据（evidence_type='JS_ANALYSIS'），
     * 结构化为 文件路径 / 代码片段 / 行号 / 调用链摘要；暂无数据时返回空结果。
     */
    @GetMapping("/{id}/business-logic-analysis")
    public Result<Map<String, Object>> getBusinessLogicAnalysis(@PathVariable Long id) {
        Long userId = getCurrentUserId();
        requireOwnedVuln(id);
        List<VulnEvidence> evidences = vulnEvidenceService.getJsAnalysisEvidence(id);
        List<Map<String, Object>> items = new ArrayList<>();
        for (VulnEvidence ev : evidences) {
            items.add(JsAnalysisParser.parse(ev));
        }
        Map<String, Object> result = new HashMap<>();
        result.put("vulnId", id);
        result.put("total", items.size());
        result.put("items", items);
        return Result.success(result);
    }

    /** 校验漏洞归属当前用户，防止越权读取他人漏洞证据 */
    private void requireOwnedVuln(Long vulnId) {
        Long userId = getCurrentUserId();
        Vulnerability vuln = vulnerabilityMapper.selectById(vulnId);
        if (vuln == null || !vuln.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "漏洞不存在或无权限查看");
        }
    }

    // 获取当前用户ID（真实）
    private Long getCurrentUserId() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        String username = authentication.getName();
        return userAccountService.getUserIdByUsername(username);
    }
}