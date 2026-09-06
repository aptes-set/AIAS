package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.dto.VulnerabilityDTO;
import com.sentinel.sentinel_x.dto.VulnerabilityQueryDTO;
import com.sentinel.sentinel_x.dto.VulnerabilityStatusDTO;
import com.sentinel.sentinel_x.dto.VulnImportDTO;
import com.sentinel.sentinel_x.entity.Vulnerability;

import java.util.List;

public interface VulnerabilityService {
    IPage<Vulnerability> getVulnerabilityPage(VulnerabilityQueryDTO dto, Long userId);
    void addVulnerability(VulnerabilityDTO dto, Long userId);
    void updateVulnerability(VulnerabilityDTO dto, Long userId);
    void updateStatus(VulnerabilityStatusDTO dto, Long userId);
    void deleteVulnerability(Long id, Long userId);
    /**
     * 批量删除漏洞（校验归属权，同时清理证据），返回实际删除数量
     */
    int deleteVulnerabilities(List<Long> ids, Long userId);

    /**
     * 批量导入漏洞记录
     */
    int importVulns(VulnImportDTO dto, Long userId);
    /**
     * 从扫描任务结果中导入漏洞（SQL注入/XSS/未授权访问插件），
     * 仅当插件确认发现漏洞（confidence > 0）时入库，返回入库条数
     */
    int importFromScanResult(Long taskId, Long userId, String resultJson);
}