package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.entity.AuthSession;
import com.sentinel.sentinel_x.mapper.AuthSessionMapper;
import com.sentinel.sentinel_x.task.TaskTreeService;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * P7-3：内网资产图（主机 → 服务 → 凭据引用）。
 *
 * <p>存哪里：task_tree 的 {@code asset_graph} 段（JSON）。**不建新表、不碰
 * asset / asset_group 的既有行为**（契约 I7）——资产图是"这次任务打到哪"的证据，
 * 与用户资产台账是两套东西。</p>
 *
 * <p>幂等：同一 host / (host, port, protocol) 重复写入只更新 last_seen 与状态，
 * 所以 pivot_exec 每次成功都能无脑调一次，不会把图撑爆。</p>
 */
@Service
@RequiredArgsConstructor
public class AssetGraphService {

    static final String TREE_KEY = "asset_graph";

    private final TaskTreeService taskTreeService;
    private final AuthSessionMapper authSessionMapper;

    // ------------------------------------------------------------------ 写

    @Transactional
    public Map<String, Object> upsertNode(String taskId, Map<String, Object> body) {
        Map<String, Object> payload = body == null ? Map.of() : body;
        String host = str(payload.get("host"));
        if (host.isBlank()) {
            throw new ContractException(400, ContractException.PARAM_ERROR,
                    "host 必填", Map.of("task_id", taskId));
        }
        int port = (int) number(payload.get("port"));
        String requestedProtocol = str(payload.get("protocol"));
        final String protocol = requestedProtocol.isBlank()
                ? (port == 443 ? "https" : "http") : requestedProtocol;
        final String now = LocalDateTime.now().toString();

        Map<String, Object> tree = taskTreeService.get(taskId);  // 任务不存在 → 404
        Map<String, Object> graph = graphOf(tree);
        Map<String, Object> hosts = hostsOf(graph);

        @SuppressWarnings("unchecked")
        Map<String, Object> node = (Map<String, Object>) hosts.computeIfAbsent(host, key -> {
            Map<String, Object> fresh = new LinkedHashMap<>();
            fresh.put("host", key);
            fresh.put("first_seen", now);
            fresh.put("last_seen", now);
            fresh.put("services", new LinkedHashMap<String, Object>());
            fresh.put("credentials", new ArrayList<String>());
            return fresh;
        });
        node.put("last_seen", now);

        if (port > 0) {
            @SuppressWarnings("unchecked")
            Map<String, Object> services = (Map<String, Object>) node.computeIfAbsent(
                    "services", key -> new LinkedHashMap<String, Object>());
            String serviceKey = port + "/" + protocol;
            @SuppressWarnings("unchecked")
            Map<String, Object> service = (Map<String, Object>) services.computeIfAbsent(
                    serviceKey, key -> {
                        Map<String, Object> fresh = new LinkedHashMap<>();
                        fresh.put("id", key);
                        fresh.put("port", port);
                        fresh.put("protocol", protocol);
                        fresh.put("first_seen", now);
                        return fresh;
                    });
            service.put("port", port);
            service.put("protocol", protocol);
            service.put("last_seen", now);
            if (payload.get("status") != null) {
                service.put("last_status", (int) number(payload.get("status")));
            }
            if (payload.get("url") != null) {
                service.put("sample_url", str(payload.get("url")));
            }
            if (payload.get("banner") != null) {
                service.put("banner", str(payload.get("banner")));
            }
            if (payload.get("channelId") != null) {
                service.put("channel_id", str(payload.get("channelId")));
            }
        }

        String sessionId = str(payload.get("sessionId"));
        if (!sessionId.isBlank()) {
            @SuppressWarnings("unchecked")
            List<String> credentials = (List<String>) node.computeIfAbsent(
                    "credentials", key -> new ArrayList<String>());
            if (!credentials.contains(sessionId)) {
                credentials.add(sessionId);
            }
        }

        graph.put("version", (int) number(graph.get("version")) + 1);
        graph.put("updated_at", now);
        tree.put(TREE_KEY, graph);
        taskTreeService.save(taskId, tree);
        return view(taskId, graph);
    }

    // ------------------------------------------------------------------ 读

    public Map<String, Object> getGraph(String taskId) {
        Map<String, Object> tree = taskTreeService.get(taskId);
        return view(taskId, graphOf(tree));
    }

    // ------------------------------------------------------------------ 结构

    @SuppressWarnings("unchecked")
    private Map<String, Object> graphOf(Map<String, Object> tree) {
        Object existing = tree.get(TREE_KEY);
        if (existing instanceof Map<?, ?> map) {
            return (Map<String, Object>) map;
        }
        Map<String, Object> fresh = new LinkedHashMap<>();
        fresh.put("version", 0);
        fresh.put("updated_at", "");
        fresh.put("hosts", new LinkedHashMap<String, Object>());
        return fresh;
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> hostsOf(Map<String, Object> graph) {
        Object existing = graph.get("hosts");
        if (existing instanceof Map<?, ?> map) {
            return (Map<String, Object>) map;
        }
        Map<String, Object> fresh = new LinkedHashMap<>();
        graph.put("hosts", fresh);
        return fresh;
    }

    /**
     * 契约视图：{@code hosts[]} + {@code services[]} + {@code credentials[]} + {@code edges[]}。
     * 凭据只给引用（session_id / label / role_tag），**绝不带明文 cookie**。
     */
    @SuppressWarnings("unchecked")
    private Map<String, Object> view(String taskId, Map<String, Object> graph) {
        Map<String, Object> hosts = hostsOf(graph);
        List<Map<String, Object>> hostViews = new ArrayList<>();
        List<Map<String, Object>> edges = new ArrayList<>();
        for (Map.Entry<String, Object> entry : hosts.entrySet()) {
            if (!(entry.getValue() instanceof Map<?, ?> rawNode)) {
                continue;
            }
            Map<String, Object> node = (Map<String, Object>) rawNode;
            Map<String, Object> hostView = new LinkedHashMap<>();
            hostView.put("host", entry.getKey());
            hostView.put("first_seen", node.get("first_seen"));
            hostView.put("last_seen", node.get("last_seen"));

            List<Map<String, Object>> services = new ArrayList<>();
            Object rawServices = node.get("services");
            if (rawServices instanceof Map<?, ?> serviceMap) {
                for (Map.Entry<?, ?> serviceEntry : serviceMap.entrySet()) {
                    if (!(serviceEntry.getValue() instanceof Map<?, ?> rawService)) {
                        continue;
                    }
                    Map<String, Object> service = new LinkedHashMap<>((Map<String, Object>) rawService);
                    services.add(service);
                    Map<String, Object> edge = new LinkedHashMap<>();
                    edge.put("from", "host:" + entry.getKey());
                    edge.put("to", "service:" + entry.getKey() + ":" + serviceEntry.getKey());
                    edge.put("type", "host_service");
                    edges.add(edge);
                }
            }
            hostView.put("services", services);

            List<Map<String, Object>> credentials = new ArrayList<>();
            Object rawCredentials = node.get("credentials");
            if (rawCredentials instanceof List<?> credentialIds) {
                Set<String> seen = new LinkedHashSet<>();
                for (Object id : credentialIds) {
                    String sessionId = str(id);
                    if (sessionId.isBlank() || !seen.add(sessionId)) {
                        continue;
                    }
                    Map<String, Object> credential = new LinkedHashMap<>();
                    credential.put("session_id", sessionId);
                    AuthSession session = authSessionMapper.selectById(sessionId);
                    if (session != null) {
                        credential.put("label", session.getLabel());
                        credential.put("role_tag", session.getRoleTag());
                        credential.put("active", AuthSessionService.isUsable(session));
                    } else {
                        credential.put("label", "");
                        credential.put("role_tag", "");
                        credential.put("active", false);
                    }
                    credentials.add(credential);
                    Map<String, Object> edge = new LinkedHashMap<>();
                    edge.put("from", "credential:" + sessionId);
                    edge.put("to", "host:" + entry.getKey());
                    edge.put("type", "credential_use");
                    edges.add(edge);
                }
            }
            hostView.put("credentials", credentials);
            hostViews.add(hostView);
        }
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("task_id", taskId);
        result.put("version", graph.get("version"));
        result.put("updated_at", graph.get("updated_at"));
        result.put("hosts", hostViews);
        result.put("edges", edges);
        return result;
    }

    private static String str(Object value) {
        return value == null ? "" : String.valueOf(value).trim();
    }

    private static double number(Object value) {
        if (value instanceof Number n) {
            return n.doubleValue();
        }
        try {
            return Double.parseDouble(String.valueOf(value));
        } catch (Exception e) {
            return 0;
        }
    }
}
