package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.entity.Asset;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.entity.VulnEvidence;
import com.sentinel.sentinel_x.entity.Vulnerability;
import com.sentinel.sentinel_x.mapper.AssetMapper;
import com.sentinel.sentinel_x.mapper.ScanTaskMapper;
import com.sentinel.sentinel_x.mapper.VulnerabilityMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 全链路证据溯源图谱服务：
 * 将漏洞、资产、任务、原始证据（请求/响应/Payload/Banner等）组织为
 * "节点-边"图结构返回，前端直接渲染溯源图谱（Canvas）。
 * 证据节点数量有服务端上限（默认 200，可通过 evidence.graph.max-nodes 配置），
 * 并支持分页参数（page/pageSize）按时间序分批返回证据链，
 * 防止极端数据（如批量导入产生的数千条证据）拖垮前端渲染。
 */
@Service
@RequiredArgsConstructor
public class EvidenceGraphService {

    /** 服务端硬上限：无论请求参数如何，单次返回的证据节点不超过该值 */
    private static final int HARD_MAX_EVIDENCE_NODES = 500;
    /** 默认单次返回的证据节点数量 */
    private static final int DEFAULT_MAX_EVIDENCE_NODES = 200;

    private final VulnerabilityMapper vulnerabilityMapper;
    private final VulnEvidenceService vulnEvidenceService;
    private final AssetMapper assetMapper;
    private final ScanTaskMapper scanTaskMapper;

    /** 可配置的默认节点上限（application.yml: evidence.graph.max-nodes） */
    @Value("${evidence.graph.max-nodes:200}")
    private int maxNodesConfig = DEFAULT_MAX_EVIDENCE_NODES;

    /**
     * 构建单个漏洞的溯源图谱（默认上限，兼容旧调用）。
     * 节点类型：vuln（中心）、asset、evidence（含 REQUEST/RESPONSE/PAYLOAD 等）。
     */
    public Map<String, Object> buildGraph(Long vulnId, Long userId) {
        return buildGraph(vulnId, userId, null, 1, DEFAULT_MAX_EVIDENCE_NODES);
    }

    /**
     * 构建单个漏洞的溯源图谱，支持节点数量限制与证据分页。
     *
     * @param maxNodes 本次请求允许的最大证据节点数（null 则用配置默认值 200，硬上限 500）
     * @param page    证据分页页码（从 1 开始）
     * @param pageSize 证据分页大小（同时受 maxNodes 约束）
     */
    public Map<String, Object> buildGraph(Long vulnId, Long userId, Integer maxNodes, Integer page, Integer pageSize) {
        Vulnerability vuln = vulnerabilityMapper.selectById(vulnId);
        if (vuln == null || !vuln.getUserId().equals(userId)) {
            return null;
        }

        // 参数收敛：上限取请求值与配置默认值中的较小者，再钳制到硬上限内
        int limit = maxNodes != null && maxNodes > 0 ? Math.min(maxNodes, maxNodesConfig) : maxNodesConfig;
        limit = Math.min(limit, HARD_MAX_EVIDENCE_NODES);
        int size = pageSize != null && pageSize > 0 ? Math.min(pageSize, limit) : limit;
        int pageNo = page != null && page > 0 ? page : 1;

        List<Map<String, Object>> nodes = new ArrayList<>();
        List<Map<String, Object>> edges = new ArrayList<>();

        // 中心节点：漏洞本身
        String vulnNodeId = "vuln-" + vuln.getId();
        Map<String, Object> vulnNode = new LinkedHashMap<>();
        vulnNode.put("id", vulnNodeId);
        vulnNode.put("type", "vuln");
        vulnNode.put("label", vuln.getVulnName());
        vulnNode.put("level", vuln.getLevel());
        vulnNode.put("status", vuln.getStatus());
        vulnNode.put("createTime", vuln.getCreateTime());
        nodes.add(vulnNode);

        // 资产节点：漏洞 -> 影响资产
        if (vuln.getAssetId() != null) {
            Asset asset = assetMapper.selectById(vuln.getAssetId());
            if (asset != null && asset.getUserId().equals(userId)) {
                Map<String, Object> assetNode = new LinkedHashMap<>();
                assetNode.put("id", "asset-" + asset.getId());
                assetNode.put("type", "asset");
                assetNode.put("label", asset.getTarget());
                assetNode.put("assetName", asset.getAssetName());
                assetNode.put("assetType", asset.getAssetType());
                nodes.add(assetNode);
                edges.add(edge(vulnNodeId, assetNode.get("id").toString(), "影响资产"));
            }
        }

        // 证据节点：按时间序（攻击链顺序）分页返回，防止一次拉取全部数据
        List<VulnEvidence> evidences = vulnEvidenceService.getEvidenceByVulnId(vulnId);
        int totalEvidence = evidences.size();
        int totalPages = size > 0 ? (totalEvidence + size - 1) / size : 1;
        int fromIndex = Math.min((pageNo - 1) * size, totalEvidence);
        int toIndex = Math.min(fromIndex + size, totalEvidence);
        List<VulnEvidence> pageEvidences = evidences.subList(fromIndex, toIndex);

        int seq = fromIndex;
        String prevEvidenceId = null;
        for (VulnEvidence ev : pageEvidences) {
            seq++;
            String evidenceId = "evidence-" + ev.getId();
            Map<String, Object> evNode = new LinkedHashMap<>();
            evNode.put("id", evidenceId);
            evNode.put("type", "evidence");
            evNode.put("evidenceType", ev.getEvidenceType());
            evNode.put("label", ev.getEvidenceType() + " #" + seq);
            evNode.put("content", ev.getContent());
            evNode.put("createTime", ev.getCreateTime());
            nodes.add(evNode);
            // 证据之间按时间顺序串联成攻击链，同时都挂在漏洞节点下
            edges.add(edge(vulnNodeId, evidenceId, "证据" + seq));
            if (prevEvidenceId != null) {
                edges.add(edge(prevEvidenceId, evidenceId, "下一步"));
            }
            prevEvidenceId = evidenceId;
        }

        Map<String, Object> graph = new HashMap<>();
        graph.put("vulnId", vuln.getId());
        graph.put("nodes", nodes);
        graph.put("edges", edges);
        graph.put("totalEvidence", totalEvidence);
        graph.put("truncated", totalEvidence > toIndex);
        // 分页元信息，前端可据此翻页加载剩余证据
        Map<String, Object> pageInfo = new HashMap<>();
        pageInfo.put("page", pageNo);
        pageInfo.put("pageSize", size);
        pageInfo.put("maxNodes", limit);
        pageInfo.put("totalPages", totalPages);
        graph.put("evidencePage", pageInfo);
        return graph;
    }

    private Map<String, Object> edge(String source, String target, String label) {
        Map<String, Object> edge = new HashMap<>();
        edge.put("source", source);
        edge.put("target", target);
        edge.put("label", label);
        return edge;
    }
}
