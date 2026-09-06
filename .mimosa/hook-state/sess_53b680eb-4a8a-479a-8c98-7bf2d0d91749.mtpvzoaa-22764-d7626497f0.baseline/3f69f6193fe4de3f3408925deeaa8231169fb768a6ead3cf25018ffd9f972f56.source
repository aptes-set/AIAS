package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.VulnImportDTO;
import com.sentinel.sentinel_x.dto.VulnerabilityDTO;
import com.sentinel.sentinel_x.dto.VulnerabilityQueryDTO;
import com.sentinel.sentinel_x.dto.VulnerabilityStatusDTO;
import com.sentinel.sentinel_x.entity.Asset;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.entity.Vulnerability;
import com.sentinel.sentinel_x.mapper.AssetMapper;
import com.sentinel.sentinel_x.mapper.ScanTaskMapper;
import com.sentinel.sentinel_x.mapper.VulnerabilityMapper;
import com.sentinel.sentinel_x.service.VulnerabilityService;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.List;

@Service
public class VulnerabilityServiceImpl implements VulnerabilityService {

    private final VulnerabilityMapper vulnerabilityMapper;
    private final ScanTaskMapper scanTaskMapper;
    private final ObjectMapper objectMapper;
    private final VulnEvidenceService vulnEvidenceService;
    private final AssetMapper assetMapper;
    private final DashboardService dashboardService;

    public VulnerabilityServiceImpl(VulnerabilityMapper vulnerabilityMapper,
                                    ScanTaskMapper scanTaskMapper,
                                    ObjectMapper objectMapper, VulnEvidenceService vulnEvidenceService, AssetMapper assetMapper,
                                    DashboardService dashboardService) {
        this.vulnerabilityMapper = vulnerabilityMapper;
        this.scanTaskMapper = scanTaskMapper;
        this.objectMapper = objectMapper;
        this.vulnEvidenceService = vulnEvidenceService;
        this.assetMapper = assetMapper;
        this.dashboardService = dashboardService;
    }

    @Override
    public IPage<Vulnerability> getVulnerabilityPage(VulnerabilityQueryDTO dto, Long userId) {
        Page<Vulnerability> page = new Page<>(dto.getPageNum(), dto.getPageSize());
        QueryWrapper<Vulnerability> wrapper = new QueryWrapper<>();
        wrapper.eq("user_id", userId);
        if (dto.getKeyword() != null && !dto.getKeyword().isEmpty()) {
            wrapper.and(w -> w.like("vuln_name", dto.getKeyword())
                    .or().like("description", dto.getKeyword()));
        }
        if (dto.getLevel() != null && !dto.getLevel().isEmpty()) {
            wrapper.eq("level", dto.getLevel());
        }
        if (dto.getStatus() != null && !dto.getStatus().isEmpty()) {
            wrapper.eq("status", dto.getStatus());
        }
        if (dto.getAssetId() != null) {
            wrapper.eq("asset_id", dto.getAssetId());
        }
        wrapper.orderByDesc("create_time");
        return vulnerabilityMapper.selectPage(page, wrapper);
    }

    @Override
    public void addVulnerability(VulnerabilityDTO dto, Long userId) {
        Vulnerability vuln = new Vulnerability();
        vuln.setVulnName(dto.getVulnName());
        vuln.setLevel(dto.getLevel());
        vuln.setStatus(dto.getStatus());
        vuln.setAssetId(dto.getAssetId());
        vuln.setDescription(dto.getDescription());
        vuln.setEvidence(dto.getEvidence());
        vuln.setFixSuggestion(dto.getFixSuggestion());
        vuln.setUserId(userId);
        vuln.setCreateTime(LocalDateTime.now());
        vulnerabilityMapper.insert(vuln);
        dashboardService.evictUserCache(userId);
    }

    @Override
    public void updateVulnerability(VulnerabilityDTO dto, Long userId) {
        Vulnerability vuln = vulnerabilityMapper.selectById(dto.getId());
        if (vuln == null || !vuln.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "漏洞不存在或无权限操作");
        }
        vuln.setVulnName(dto.getVulnName());
        vuln.setLevel(dto.getLevel());
        vuln.setStatus(dto.getStatus());
        vuln.setAssetId(dto.getAssetId());
        vuln.setDescription(dto.getDescription());
        vuln.setEvidence(dto.getEvidence());
        vuln.setFixSuggestion(dto.getFixSuggestion());
        vuln.setUpdateTime(LocalDateTime.now());
        vulnerabilityMapper.updateById(vuln);
        dashboardService.evictUserCache(userId);
    }

    @Override
    public void updateStatus(VulnerabilityStatusDTO dto, Long userId) {
        Vulnerability vuln = vulnerabilityMapper.selectById(dto.getId());
        if (vuln == null || !vuln.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "漏洞不存在或无权限操作");
        }
        vuln.setStatus(dto.getStatus());
        vuln.setUpdateTime(LocalDateTime.now());
        vulnerabilityMapper.updateById(vuln);
        dashboardService.evictUserCache(userId);
    }

    @Override
    public void deleteVulnerability(Long id, Long userId) {
        Vulnerability vuln = vulnerabilityMapper.selectById(id);
        if (vuln == null || !vuln.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "漏洞不存在或无权限操作");
        }
        vulnerabilityMapper.deleteById(id);
        vulnEvidenceService.deleteByVulnId(id);
        dashboardService.evictUserCache(userId);
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public int deleteVulnerabilities(List<Long> ids, Long userId) {
        if (ids == null || ids.isEmpty()) {
            return 0;
        }
        int deleted = 0;
        for (Long id : ids) {
            Vulnerability vuln = vulnerabilityMapper.selectById(id);
            if (vuln == null || !vuln.getUserId().equals(userId)) {
                continue;
            }
            deleted += vulnerabilityMapper.deleteById(id);
            vulnEvidenceService.deleteByVulnId(id);
        }
        if (deleted > 0) {
            dashboardService.evictUserCache(userId);
        }
        return deleted;
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public int importVulns(VulnImportDTO dto, Long userId) {
        ScanTask task = scanTaskMapper.selectById(dto.getTaskId());
        if (task == null || !task.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "任务不存在或无权操作");
        }

        int successCount = 0;
        for (VulnImportDTO.VulnItem item : dto.getVulns()) {
            if (item.getVulnName() == null || item.getVulnName().isBlank()) {
                continue;
            }
            Vulnerability vuln = new Vulnerability();
            vuln.setVulnName(item.getVulnName());
            vuln.setLevel(item.getLevel());
            vuln.setStatus(item.getStatus() != null ? item.getStatus() : "待处理");
            vuln.setAssetId(item.getAssetId());
            vuln.setDescription(item.getDescription());
            vuln.setEvidence(item.getEvidence());
            vuln.setFixSuggestion(item.getFixSuggestion());
            vuln.setUserId(userId);
            vuln.setCreateTime(LocalDateTime.now());
            vuln.setUpdateTime(LocalDateTime.now());
            vulnerabilityMapper.insert(vuln);

            // ===== 新增：写入证据 =====
            if (item.getEvidence() != null && !item.getEvidence().isBlank()) {
                vulnEvidenceService.saveEvidence(vuln.getId(), "PAYLOAD", item.getEvidence());
            }

            successCount++;
        }
        if (successCount > 0) {
            dashboardService.evictUserCache(userId);
        }
        return successCount;
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public int importFromScanResult(Long taskId, Long userId, String resultJson) {
        if (resultJson == null || resultJson.isBlank()) {
            return 0;
        }
        JsonNode root;
        try {
            root = objectMapper.readTree(resultJson);
        } catch (Exception e) {
            return 0;
        }

        double confidence = root.path("confidence").asDouble(0);
        if (confidence <= 0) {
            return 0;
        }

        String vulnName = root.path("vuln_name").asText("未知漏洞");
        String level = root.path("level").asText("中危");
        String target = root.path("target").asText("");
        JsonNode evidenceNode = root.path("evidence");
        // 解析资产目标（由 ScanTaskConsumer 注入）
        String assetTarget = root.path("_asset_target").asText(null);

        // 查询关联资产ID
        Long assetId = null;
        if (assetTarget != null && !assetTarget.isBlank()) {
            QueryWrapper<Asset> assetWrapper = new QueryWrapper<>();
            assetWrapper.eq("user_id", userId).eq("target", assetTarget);
            Asset asset = assetMapper.selectOne(assetWrapper);
            if (asset != null) {
                assetId = asset.getId();
            }
        }

        StringBuilder desc = new StringBuilder();
        desc.append("目标: ").append(target);
        if (evidenceNode.isObject()) {
            String param = evidenceNode.path("param").asText(null);
            if (param != null && !param.isEmpty()) {
                desc.append("，参数: ").append(param);
            }
            String payload = evidenceNode.path("payload").asText(null);
            if (payload != null && !payload.isEmpty()) {
                desc.append("，payload: ").append(payload);
            }
            String responseSnippet = evidenceNode.path("response_snippet").asText(null);
            if (responseSnippet != null && !responseSnippet.isEmpty()) {
                // 截取前100字符，避免描述过长
                desc.append("，响应摘要: ").append(responseSnippet.substring(0, Math.min(100, responseSnippet.length())));
            }
        }

        QueryWrapper<Vulnerability> dupWrapper = new QueryWrapper<>();
        dupWrapper.eq("user_id", userId)
                .eq("vuln_name", vulnName)
                .eq("description", desc.toString());
        Vulnerability existing = vulnerabilityMapper.selectOne(dupWrapper);
        if (existing != null) {
            // 如果已有记录但 asset_id 为空，且当前能解析到 assetId，则更新
            if (existing.getAssetId() == null && assetId != null) {
                existing.setAssetId(assetId);
                existing.setUpdateTime(LocalDateTime.now());
                vulnerabilityMapper.updateById(existing);
            }
            // 回填来源任务 ID，供"扫描任务分析历史"按任务反查漏洞
            if (existing.getTaskId() == null && taskId != null) {
                existing.setTaskId(taskId);
                existing.setUpdateTime(LocalDateTime.now());
                vulnerabilityMapper.updateById(existing);
            }
            return 0;
        }

        String evidence;
        try {
            evidence = (evidenceNode.isMissingNode() || evidenceNode.isNull())
                    ? null : objectMapper.writeValueAsString(evidenceNode);
        } catch (Exception e) {
            evidence = null;
        }

        Vulnerability vuln = new Vulnerability();
        vuln.setVulnName(vulnName);
        vuln.setLevel(level);
        vuln.setStatus("待处理");
        vuln.setAssetId(assetId);
        vuln.setTaskId(taskId);
        vuln.setDescription(desc.toString());
        vuln.setEvidence(evidence);
        vuln.setFixSuggestion(buildFixSuggestion(vulnName));
        vuln.setUserId(userId);
        vuln.setCreateTime(LocalDateTime.now());
        vuln.setUpdateTime(LocalDateTime.now());
        vulnerabilityMapper.insert(vuln);

        // ... 前面的 evidence 构建和漏洞插入保持不变 ...

// ===== 修改：结构化证据写入 =====
        if (evidenceNode.isObject()) {
            saveStructuredEvidence(vuln.getId(), evidenceNode);
        } else if (evidenceNode.isValueNode()) {
            String evidenceStr = evidenceNode.asText();
            if (!evidenceStr.isBlank()) {
                vulnEvidenceService.saveEvidence(vuln.getId(), "PAYLOAD", evidenceStr);
            }
        }

        dashboardService.evictUserCache(userId);
        return 1;
    }

    private void saveStructuredEvidence(Long vulnId, JsonNode evidenceNode) {
        java.util.Iterator<java.util.Map.Entry<String, JsonNode>> fields = evidenceNode.fields();
        while (fields.hasNext()) {
            java.util.Map.Entry<String, JsonNode> entry = fields.next();
            String key = entry.getKey();
            JsonNode valueNode = entry.getValue();
            String content = valueNode.isValueNode() ? valueNode.asText() : valueNode.toString();
            String type = mapEvidenceType(key);
            vulnEvidenceService.saveEvidence(vulnId, type, content);
        }
    }

    private String mapEvidenceType(String key) {
        switch (key) {
            case "param": return "PARAM";
            case "payload": return "PAYLOAD";
            case "response_snippet": return "RESPONSE";
            case "request": return "REQUEST";
            case "url": return "URL";
            // 引擎五维一体 AI 分析结果（AuthorizedPentestEngine.scan 自动产出），
            // 按引擎 evidence 键名映射为 AI_ 证据类型，供漏洞详情各标签页优先展示
            case "dev_mindset_result": return "AI_DEV_MINDSET";
            case "psychology_profile": return "AI_PSYCHOLOGY_PROFILE";
            case "dataflow_findings": return "AI_DATAFLOW_FINDING";
            case "ai_test_results": return "AI_BLACKBOX_TEST";
            case "ai_fusion": return "AI_FUSION";
            default: return "DETAIL";
        }
    }

    private String buildFixSuggestion(String vulnName) {
        if (vulnName == null) {
            return "请人工复核扫描结果并制定修复方案";
        }
        if (vulnName.contains("SQL")) {
            return "使用参数化查询/预编译语句替代字符串拼接，对输入做白名单校验，最小化数据库账号权限";
        }
        if (vulnName.contains("XSS")) {
            return "对输出到 HTML 的内容做实体编码，设置 HttpOnly Cookie 并配置内容安全策略（CSP）";
        }
        if (vulnName.contains("未授权")) {
            return "为服务启用认证（强密码/ACL），仅绑定内网地址，并通过防火墙限制访问来源";
        }
        return "请人工复核扫描结果并制定修复方案";
    }
}