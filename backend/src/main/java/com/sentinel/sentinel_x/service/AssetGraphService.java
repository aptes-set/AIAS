package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.entity.AuthSession;
import com.sentinel.sentinel_x.mapper.AuthSessionMapper;
import com.sentinel.sentinel_x.task.TaskTreeService;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * P7-3：内网资产图（主机 → 服务 → 凭据引用）。
 *
 * <p><b>只读兼容投影</b>：唯一资产真源是 runtime AssetGraph。本服务只读取旧
 * task_tree.asset_graph JSON 供历史 UI/一次性导入，不再提供 upsertNode。</p>
 */
@Service
@RequiredArgsConstructor
public class AssetGraphService {

    static final String TREE_KEY = "asset_graph";

    private final TaskTreeService taskTreeService;
    private final AuthSessionMapper authSessionMapper;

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
