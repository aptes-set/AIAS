package com.sentinel.sentinel_x.task;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.entity.TaskClaimRecord;
import com.sentinel.sentinel_x.entity.TaskEvidenceRecord;
import com.sentinel.sentinel_x.entity.TaskExperimentRecord;
import com.sentinel.sentinel_x.entity.TaskFindingRecord;
import com.sentinel.sentinel_x.entity.TaskPocRecord;
import com.sentinel.sentinel_x.entity.TaskRecord;
import com.sentinel.sentinel_x.entity.TaskScopeRecord;
import com.sentinel.sentinel_x.mapper.TaskClaimRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskEvidenceRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskExperimentRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskFindingRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskPocRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskScopeRecordMapper;
import com.sentinel.sentinel_x.service.EngagementGate;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;

/**
 * P5 claims / experiments / PoCs 的读写与 replay（契约 §1 §2）。
 *
 * <p>三条硬约束：</p>
 * <ol>
 *   <li>任何写入同时落一条 {@code task_event}（claim_updated / experiment_recorded / poc_created）；</li>
 *   <li>{@link #assertConfirmedAllowed} 是 P5-05 的唯一门禁实现：confirmed finding 必须
 *       关联 verified=1 的 PoC，否则 409 {@code POC_REQUIRED}；</li>
 *   <li>replay 的目标 host 必须在 {@code task_scope} 允许列表内，越界 409 {@code SCOPE_DENIED}，
 *       不允许“先发出去再说”。</li>
 * </ol>
 *
 * <p>ROE-01/ROE-02（N-29，2026-12-10）：{@code task_scope} 只回答“这个 host 在不在
 * 任务白名单里”，它回答不了“谁授权、授权到什么时候”。PoC replay 是**真发请求**
 * 的执行点，必须在发送前再过一次 {@link EngagementGate}：交战 active + 落在
 * [window_start, window_end] + 目标在 targets(in_scope) 里，任一不满足 → 409
 * {@code ROE_DENIED}，并且落一条 {@code roe_denied} 事件（{@code layer=poe_replay}）。
 * 顺序刻意放在 scope 之后：白名单外的主机仍然按 {@code SCOPE_DENIED} 报，
 * 历史契约不变；只有“白名单内但没有授权”才落到这一层。</p>*/
@Slf4j
@Service
@RequiredArgsConstructor
public class TaskPocService {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final List<String> CLAIM_STATUSES = List.of("open", "supported", "refuted", "unknown");
    private static final List<String> OUTCOMES =
            List.of("confirmed", "refuted", "inconclusive", "error");
    private static final List<String> CONFIDENCE = List.of("low", "medium", "high");
    private static final int BODY_PREVIEW_CHARS = 2000;
    private static final int MAX_REQUEST_BYTES = 512 * 1024;
    /** ROE 拒绝的审计层标：PoC 回放这条路径（与 pivot 的层标区分开）。 */
    public static final String ROE_LAYER = "poe_replay";
    public static final String ROE_DENIED = "ROE_DENIED";

    private final TaskRecordMapper taskMapper;
    private final TaskScopeRecordMapper scopeMapper;
    private final TaskClaimRecordMapper claimMapper;
    private final TaskExperimentRecordMapper experimentMapper;
    private final TaskPocRecordMapper pocMapper;
    private final TaskFindingRecordMapper findingMapper;
    private final TaskEvidenceRecordMapper evidenceMapper;
    private final TaskEventAppender eventAppender;
    /** ROE 执行点判定（P13 EngagementGate）：active + window + targets，判一次不复制口径。 */
    private final EngagementGate engagementGate;

    // ------------------------------------------------------------------ claims

    public List<Map<String, Object>> listClaims(String taskId) {
        requireTask(taskId);
        QueryWrapper<TaskClaimRecord> query = new QueryWrapper<>();
        query.eq("task_id", taskId).orderByAsc("created_at");
        List<Map<String, Object>> result = new ArrayList<>();
        for (TaskClaimRecord claim : claimMapper.selectList(query)) {
            result.add(claimView(claim));
        }
        return result;
    }

    @Transactional
    public Map<String, Object> upsertClaim(String taskId, Map<String, Object> body) {
        requireTask(taskId);
        String claimKey = text(body, "claim_key", "claimKey", "key");
        if (claimKey == null || claimKey.isBlank()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "claim_key 必填");
        }
        if (claimKey.length() > 128) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "claim_key 过长（上限 128）");
        }
        String status = normalize(text(body, "status"), CLAIM_STATUSES, "open", "status");
        String statement = text(body, "statement", "text", "claim");
        String hypothesisId = text(body, "hypothesis_id", "hypothesisId");

        QueryWrapper<TaskClaimRecord> query = new QueryWrapper<>();
        query.eq("task_id", taskId).eq("claim_key", claimKey).last("LIMIT 1");
        TaskClaimRecord existing = claimMapper.selectOne(query);
        boolean created = existing == null;
        TaskClaimRecord claim = created ? new TaskClaimRecord() : existing;
        if (created) {
            claim.setId(UUID.randomUUID().toString());
            claim.setTaskId(taskId);
            claim.setCreatedAt(LocalDateTime.now());
        }
        claim.setClaimKey(claimKey);
        claim.setStatement(statement);
        claim.setStatus(status);
        claim.setHypothesisId(hypothesisId);
        claim.setUpdatedAt(LocalDateTime.now());
        if (created) {
            claimMapper.insert(claim);
        } else {
            claimMapper.updateById(claim);
        }
        eventAppender.append(taskId, "claim_updated", Map.of(
                "claim_id", claim.getId(),
                "claim_key", claimKey,
                "status", status,
                "created", created));
        return claimView(claim);
    }

    // ------------------------------------------------------------------ experiments

    public List<Map<String, Object>> listExperiments(String taskId) {
        requireTask(taskId);
        QueryWrapper<TaskExperimentRecord> query = new QueryWrapper<>();
        query.eq("task_id", taskId).orderByAsc("created_at");
        List<Map<String, Object>> result = new ArrayList<>();
        for (TaskExperimentRecord experiment : experimentMapper.selectList(query)) {
            result.add(experimentView(experiment));
        }
        return result;
    }

    @Transactional
    public Map<String, Object> addExperiment(String taskId, Map<String, Object> body) {
        requireTask(taskId);
        String claimId = text(body, "claim_id", "claimId");
        if (claimId != null && !claimId.isBlank()) {
            TaskClaimRecord claim = claimMapper.selectById(claimId);
            if (claim == null || !taskId.equals(claim.getTaskId())) {
                throw new BusinessException(ErrorCode.PARAM_ERROR, "claim 不存在或不属于当前任务");
            }
        }
        List<String> evidenceIds = requireOwnedEvidence(taskId, body.get("evidence_ids"));
        String outcome = normalize(text(body, "outcome"), OUTCOMES, "inconclusive", "outcome");

        TaskExperimentRecord experiment = new TaskExperimentRecord();
        experiment.setId(UUID.randomUUID().toString());
        experiment.setTaskId(taskId);
        experiment.setClaimId(claimId == null || claimId.isBlank() ? null : claimId);
        String method = text(body, "method");
        experiment.setMethod(method == null || method.isBlank() ? "manual" : method.trim());
        experiment.setRequest(text(body, "request"));
        experiment.setResponse(text(body, "response"));
        experiment.setOutcome(outcome);
        experiment.setSummary(text(body, "summary"));
        experiment.setEvidenceIds(write(evidenceIds));
        experiment.setCreatedAt(LocalDateTime.now());
        experimentMapper.insert(experiment);

        eventAppender.append(taskId, "experiment_recorded", Map.of(
                "experiment_id", experiment.getId(),
                "claim_id", experiment.getClaimId() == null ? "" : experiment.getClaimId(),
                "method", experiment.getMethod(),
                "outcome", outcome,
                "evidence_ids", evidenceIds));
        return experimentView(experiment);
    }

    // ------------------------------------------------------------------ pocs

    public List<Map<String, Object>> listPocs(String taskId) {
        requireTask(taskId);
        QueryWrapper<TaskPocRecord> query = new QueryWrapper<>();
        query.eq("task_id", taskId).orderByAsc("created_at");
        List<Map<String, Object>> result = new ArrayList<>();
        for (TaskPocRecord poc : pocMapper.selectList(query)) {
            result.add(pocView(poc));
        }
        return result;
    }

    @Transactional
    public Map<String, Object> addPoc(String taskId, Map<String, Object> body) {
        requireTask(taskId);
        String name = text(body, "name", "title");
        if (name == null || name.isBlank()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "name 必填");
        }
        String requestRaw = text(body, "request_raw", "requestRaw", "request");
        if (requestRaw == null || requestRaw.isBlank()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "request_raw 必填");
        }
        String findingId = text(body, "finding_id", "findingId");
        if (findingId != null && !findingId.isBlank()) {
            TaskFindingRecord finding = findingMapper.selectById(findingId);
            if (finding == null || !taskId.equals(finding.getTaskId())) {
                throw new BusinessException(ErrorCode.PARAM_ERROR, "finding 不存在或不属于当前任务");
            }
        }
        List<String> evidenceIds = requireOwnedEvidence(taskId, body.get("evidence_ids"));
        String confidence = normalize(text(body, "confidence"), CONFIDENCE, "medium", "confidence");
        int verified = boolInt(body, "verified") ? 1 : 0;

        String requestedId = text(body, "id", "poc_id", "pocId");
        TaskPocRecord poc = null;
        if (requestedId != null && !requestedId.isBlank()) {
            poc = pocMapper.selectById(requestedId);
            if (poc != null && !taskId.equals(poc.getTaskId())) {
                throw new BusinessException(ErrorCode.PARAM_ERROR, "PoC 不属于当前任务");
            }
        }
        boolean created = poc == null;
        if (created) {
            poc = new TaskPocRecord();
            poc.setId(UUID.randomUUID().toString());
            poc.setTaskId(taskId);
            poc.setCreatedAt(LocalDateTime.now());
        }
        poc.setName(name.trim());
        poc.setFindingId(findingId == null || findingId.isBlank() ? null : findingId);
        poc.setRequestRaw(requestRaw);
        poc.setResponseRaw(text(body, "response_raw", "responseRaw", "response"));
        poc.setReproduceSteps(text(body, "reproduce_steps", "reproduceSteps"));
        poc.setExpectedResult(text(body, "expected_result", "expectedResult"));
        poc.setEvidenceIds(write(evidenceIds));
        poc.setConfidence(confidence);
        poc.setVerified(verified);
        if (created) {
            pocMapper.insert(poc);
        } else {
            pocMapper.updateById(poc);
        }
        eventAppender.append(taskId, "poc_created", Map.of(
                "poc_id", poc.getId(),
                "name", poc.getName(),
                "verified", verified,
                "created", created));
        return pocView(poc);
    }

    /**
     * P5-05 硬门禁：confirmed finding 必须挂在 verified=1 的 PoC 上。
     * 无 poc_id、PoC 不存在、PoC 属于其它任务、PoC 未验证 → 一律 409 POC_REQUIRED。
     */
    public void assertConfirmedAllowed(String taskId, String pocId) {
        if (pocId == null || pocId.isBlank()) {
            throw ContractException.pocRequired(taskId, pocId, "poc_id 为空");
        }
        TaskPocRecord poc = pocMapper.selectById(pocId);
        if (poc == null || !taskId.equals(poc.getTaskId())) {
            throw ContractException.pocRequired(taskId, pocId, "PoC 不存在或不属于当前任务");
        }
        if (poc.getVerified() == null || poc.getVerified() != 1) {
            throw ContractException.pocRequired(taskId, pocId, "PoC verified=0（尚未复现）");
        }
    }

    // ------------------------------------------------------------------ replay

    /**
     * 按 {@code request_raw} 真发一次请求。
     *
     * @return {@code {status, headers, bodyPreview, matchedExpected, evidence:false}}
     * @throws ContractException 404 POC_NOT_FOUND / 409 SCOPE_DENIED
     */
    public Map<String, Object> replay(String taskId, String pocId) {
        requireTask(taskId);
        TaskPocRecord poc = pocId == null ? null : pocMapper.selectById(pocId);
        if (poc == null || !taskId.equals(poc.getTaskId())) {
            throw new ContractException(404, "POC_NOT_FOUND", "PoC 不存在", Map.of(
                    "task_id", taskId, "poc_id", pocId == null ? "" : pocId));
        }
        PocRequest request = parseRequest(poc.getRequestRaw());
        URI uri = request.uri();
        assertScopeAllows(taskId, uri);
        // ROE：真发请求之前再过授权闸门（active + window + targets-in-scope）。
        assertRoeAllows(taskId, uri);

        long startedAt = System.currentTimeMillis();
        try {
            HttpClient client = HttpClient.newBuilder()
                    // 显式 HTTP/1.1：JDK 默认 HTTP_2 会在明文请求里加 h2c upgrade 头，
                    // uvicorn/h11 一类服务端会直接回 "Invalid HTTP request received"（400）。
                    .version(HttpClient.Version.HTTP_1_1)
                    .connectTimeout(Duration.ofSeconds(5))
                    .followRedirects(HttpClient.Redirect.NEVER)
                    .build();
            HttpRequest.Builder builder = HttpRequest.newBuilder(uri)
                    .timeout(Duration.ofSeconds(15));
            request.headers().forEach(builder::header);
            if (request.body() == null || request.body().isEmpty()) {
                builder.method(request.method(), HttpRequest.BodyPublishers.noBody());
            } else {
                builder.method(request.method(),
                        HttpRequest.BodyPublishers.ofString(request.body()));
            }
            HttpResponse<String> response = client.send(builder.build(),
                    HttpResponse.BodyHandlers.ofString());
            Map<String, Object> result = new LinkedHashMap<>();
            result.put("status", response.statusCode());
            Map<String, Object> headers = new LinkedHashMap<>();
            response.headers().map().forEach((key, values) -> headers.put(key, values));
            result.put("headers", headers);
            String body = response.body() == null ? "" : response.body();
            result.put("bodyPreview", body.length() <= BODY_PREVIEW_CHARS
                    ? body : body.substring(0, BODY_PREVIEW_CHARS) + "…");
            result.put("matchedExpected", matchedExpected(poc, response.statusCode(), body));
            result.put("evidence", false);
            result.put("method", request.method());
            result.put("url", uri.toString());
            result.put("elapsedMs", System.currentTimeMillis() - startedAt);
            return result;
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            return failedResult(request, uri, startedAt, "interrupted");
        } catch (Exception e) {
            log.warn("PoC replay 失败 taskId={} pocId={} url={}: {}",
                    taskId, pocId, uri, e.toString());
            return failedResult(request, uri, startedAt, e.toString());
        }
    }

    private Map<String, Object> failedResult(PocRequest request, URI uri, long startedAt, String error) {
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("status", 0);
        result.put("headers", Map.of());
        result.put("bodyPreview", "");
        result.put("matchedExpected", false);
        result.put("evidence", false);
        result.put("method", request.method());
        result.put("url", uri == null ? "" : uri.toString());
        result.put("elapsedMs", System.currentTimeMillis() - startedAt);
        result.put("error", error);
        return result;
    }

    private boolean matchedExpected(TaskPocRecord poc, int status, String body) {
        String expected = poc.getExpectedResult();
        if (expected == null || expected.isBlank()) {
            return false;
        }
        String trimmed = expected.trim();
        if (trimmed.matches("\\d{3}")) {
            return status == Integer.parseInt(trimmed);
        }
        return body != null && body.contains(trimmed);
    }

    // ------------------------------------------------------------------ scope guard

    /**
     * ROE 闸门（ROE-01/ROE-02）：replay 是真发请求的执行点，必须同时满足
     * 交战 active + 当前时间在窗口内 + 目标在 targets(in_scope) 内。
     *
     * <p>不满足 → 409 {@code ROE_DENIED}，并落 {@code roe_denied} 事件
     * （{@code layer=poe_replay}，含 {@code code}/{@code reason}，可追责到具体原因）。
     * 判定复用 {@link EngagementGate#checkTarget}：口径只有一处，pivot 与 replay
     * 不会漂移。没有交战同样拒绝——「没授权」不等于「默认放行」。</p>
     */
    public void assertRoeAllows(String taskId, URI uri) {
        String host = uri == null || uri.getHost() == null ? "" : uri.getHost();
        Map<String, Object> roe = engagementGate.checkTarget(taskId, host);
        if (Boolean.TRUE.equals(roe.get("active"))) {
            return;
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        for (Map.Entry<String, Object> entry : roe.entrySet()) {
            // EngagementGate 的窗口字段是 LocalDateTime；ObjectMapper 没装
            // JavaTimeModule，直接塞进去会让 TaskEventAppender 静默写 "{}"
            // （审计看起来"有事件"，实际啥也没记）。
            Object value = entry.getValue();
            payload.put(entry.getKey(),
                    value instanceof java.time.temporal.Temporal ? String.valueOf(value) : value);
        }
        payload.put("layer", ROE_LAYER);
        payload.put("task_id", taskId);
        payload.put("host", host);
        payload.put("action", "poc_replay");
        try {
            eventAppender.append(taskId, "roe_denied", payload);
        } catch (RuntimeException exc) {
            // 审计写失败不能把拒绝变成放行；记日志后继续拒绝。
            log.warn("写 roe_denied 事件失败 taskId={} host={}: {}", taskId, host, exc.toString());
        }
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("task_id", taskId);
        details.put("host", host);
        details.put("layer", ROE_LAYER);
        details.put("roe_code", roe.get("code"));
        details.put("reason", roe.get("reason"));
        throw new ContractException(409, ROE_DENIED,
                "PoC replay 被 ROE 拒绝：" + roe.get("reason"), details);
    }

    /** 目标 host 必须在 task_scope 允许列表内，否则 409 SCOPE_DENIED（fail-closed）。 */
    public void assertScopeAllows(String taskId, URI uri) {
        if (uri == null || uri.getHost() == null) {
            throw ContractException.scopeDenied(taskId, uri == null ? "" : uri.toString());
        }
        if (!"http".equalsIgnoreCase(uri.getScheme()) && !"https".equalsIgnoreCase(uri.getScheme())) {
            throw ContractException.scopeDenied(taskId, uri.getScheme() + "://" + uri.getHost());
        }
        TaskScopeRecord scopeRecord = scopeMapper.selectById(taskId);
        List<String> allowed = allowHosts(scopeRecord);
        String host = uri.getHost().toLowerCase(Locale.ROOT);
        String hostWithPort = uri.getPort() > 0 ? host + ":" + uri.getPort() : host;
        boolean ok = allowed.stream().anyMatch(entry -> {
            String candidate = entry.toLowerCase(Locale.ROOT).trim();
            return "*".equals(candidate)
                    || candidate.equals(host)
                    || candidate.equals(hostWithPort);
        });
        if (!ok) {
            throw ContractException.scopeDenied(taskId, hostWithPort);
        }
    }

    private List<String> allowHosts(TaskScopeRecord scopeRecord) {
        if (scopeRecord == null || scopeRecord.getScope() == null) {
            return List.of();
        }
        Object parsed = readValue(scopeRecord.getScope(), Map.of());
        if (!(parsed instanceof Map<?, ?> scope)) {
            return List.of();
        }
        for (String key : List.of("allow_hosts", "allowHosts", "allowed_hosts", "hosts")) {
            Object value = scope.get(key);
            if (value instanceof List<?> list) {
                List<String> hosts = new ArrayList<>();
                for (Object item : list) {
                    if (item != null) {
                        hosts.add(String.valueOf(item));
                    }
                }
                if (!hosts.isEmpty()) {
                    return hosts;
                }
            }
        }
        return List.of();
    }

    // ------------------------------------------------------------------ request parsing

    private PocRequest parseRequest(String raw) {
        String text = raw == null ? "" : raw.trim();
        if (text.isEmpty()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "request_raw 为空，无法 replay");
        }
        if (text.startsWith("{")) {
            return parseJsonRequest(text);
        }
        if (text.toLowerCase(Locale.ROOT).startsWith("curl")) {
            return parseCurl(text);
        }
        if (text.matches("(?is)^[a-z]+\\s+\\S+.*")) {
            String first = text.split("\\s+")[0].toUpperCase(Locale.ROOT);
            if (List.of("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS").contains(first)) {
                return parseRawHttp(text);
            }
        }
        if (text.startsWith("http://") || text.startsWith("https://")) {
            return new PocRequest("GET", URI.create(text), Map.of(), "");
        }
        throw new BusinessException(ErrorCode.PARAM_ERROR,
                "无法解析 request_raw（支持 curl / 原始 HTTP 报文 / {method,url,headers,body} JSON）");
    }

    private PocRequest parseJsonRequest(String text) {
        Object parsed = readValue(text, null);
        if (!(parsed instanceof Map<?, ?> map)) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "request_raw JSON 无法解析");
        }
        String url = map.get("url") == null ? "" : String.valueOf(map.get("url"));
        if (url.isBlank()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "request_raw.url 必填");
        }
        String method = map.get("method") == null ? "GET" : String.valueOf(map.get("method"));
        Map<String, String> headers = new LinkedHashMap<>();
        if (map.get("headers") instanceof Map<?, ?> headerMap) {
            for (Map.Entry<?, ?> entry : headerMap.entrySet()) {
                headers.put(String.valueOf(entry.getKey()), String.valueOf(entry.getValue()));
            }
        }
        String body = map.get("body") == null ? "" : String.valueOf(map.get("body"));
        return new PocRequest(method.toUpperCase(Locale.ROOT), URI.create(url), headers, body);
    }

    private PocRequest parseCurl(String text) {
        List<String> tokens = shellSplit(text);
        String method = null;
        String url = null;
        String body = "";
        Map<String, String> headers = new LinkedHashMap<>();
        for (int i = 1; i < tokens.size(); i++) {
            String token = tokens.get(i);
            String next = i + 1 < tokens.size() ? tokens.get(i + 1) : null;
            switch (token) {
                case "-X", "--request" -> {
                    if (next != null) {
                        method = next.toUpperCase(Locale.ROOT);
                        i++;
                    }
                }
                case "-H", "--header" -> {
                    if (next != null) {
                        int colon = next.indexOf(':');
                        if (colon > 0) {
                            headers.put(next.substring(0, colon).trim(), next.substring(colon + 1).trim());
                        }
                        i++;
                    }
                }
                case "-d", "--data", "--data-raw", "--data-binary", "--data-ascii" -> {
                    if (next != null) {
                        body = next;
                        if (method == null) {
                            method = "POST";
                        }
                        i++;
                    }
                }
                case "-u", "--user", "-o", "--output", "-A", "--user-agent" -> i++;
                default -> {
                    if (!token.startsWith("-") && (token.startsWith("http://") || token.startsWith("https://"))) {
                        url = token;
                    }
                }
            }
        }
        if (url == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "curl 里没有可识别的 URL");
        }
        return new PocRequest(method == null ? "GET" : method, URI.create(url), headers, body);
    }

    private PocRequest parseRawHttp(String text) {
        String[] lines = text.replace("\r\n", "\n").split("\n", -1);
        String[] requestLine = lines[0].trim().split("\\s+");
        String method = requestLine[0].toUpperCase(Locale.ROOT);
        String path = requestLine.length > 1 ? requestLine[1] : "/";
        Map<String, String> headers = new LinkedHashMap<>();
        int index = 1;
        for (; index < lines.length; index++) {
            String line = lines[index];
            if (line.isBlank()) {
                index++;
                break;
            }
            int colon = line.indexOf(':');
            if (colon > 0) {
                headers.put(line.substring(0, colon).trim(), line.substring(colon + 1).trim());
            }
        }
        StringBuilder body = new StringBuilder();
        for (; index < lines.length; index++) {
            body.append(lines[index]);
            if (index < lines.length - 1) {
                body.append("\n");
            }
        }
        String host = null;
        for (Map.Entry<String, String> entry : headers.entrySet()) {
            if ("host".equalsIgnoreCase(entry.getKey())) {
                host = entry.getValue();
            }
        }
        if (host == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "原始 HTTP 报文缺少 Host 头");
        }
        String url = path.startsWith("http://") || path.startsWith("https://")
                ? path : "http://" + host + (path.startsWith("/") ? path : "/" + path);
        return new PocRequest(method, URI.create(url), headers, body.toString());
    }

    /** 最小 shell 分词：支持单引号/双引号包裹与反斜杠转义，够解析 curl 命令即可。 */
    static List<String> shellSplit(String text) {
        List<String> tokens = new ArrayList<>();
        StringBuilder current = new StringBuilder();
        char quote = 0;
        boolean inToken = false;
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            if (quote != 0) {
                if (c == quote) {
                    quote = 0;
                } else if (c == '\\' && quote == '"' && i + 1 < text.length()) {
                    current.append(text.charAt(++i));
                } else {
                    current.append(c);
                }
                inToken = true;
                continue;
            }
            if (c == '\'' || c == '"') {
                quote = c;
                inToken = true;
                continue;
            }
            if (c == '\\' && i + 1 < text.length()) {
                current.append(text.charAt(++i));
                inToken = true;
                continue;
            }
            if (Character.isWhitespace(c)) {
                if (inToken) {
                    tokens.add(current.toString());
                    current.setLength(0);
                    inToken = false;
                }
                continue;
            }
            current.append(c);
            inToken = true;
        }
        if (inToken) {
            tokens.add(current.toString());
        }
        return tokens;
    }

    // ------------------------------------------------------------------ helpers

    private Map<String, Object> claimView(TaskClaimRecord claim) {
        Map<String, Object> view = new LinkedHashMap<>();
        view.put("id", claim.getId());
        view.put("task_id", claim.getTaskId());
        view.put("claim_key", claim.getClaimKey());
        view.put("statement", claim.getStatement());
        view.put("status", claim.getStatus());
        view.put("hypothesis_id", claim.getHypothesisId());
        view.put("created_at", claim.getCreatedAt());
        view.put("updated_at", claim.getUpdatedAt());
        return view;
    }

    private Map<String, Object> experimentView(TaskExperimentRecord experiment) {
        Map<String, Object> view = new LinkedHashMap<>();
        view.put("id", experiment.getId());
        view.put("task_id", experiment.getTaskId());
        view.put("claim_id", experiment.getClaimId());
        view.put("method", experiment.getMethod());
        view.put("request", experiment.getRequest());
        view.put("response", experiment.getResponse());
        view.put("outcome", experiment.getOutcome());
        view.put("summary", experiment.getSummary());
        view.put("evidence_ids", readValue(experiment.getEvidenceIds(), List.of()));
        view.put("created_at", experiment.getCreatedAt());
        return view;
    }

    private Map<String, Object> pocView(TaskPocRecord poc) {
        Map<String, Object> view = new LinkedHashMap<>();
        view.put("id", poc.getId());
        view.put("task_id", poc.getTaskId());
        view.put("finding_id", poc.getFindingId());
        view.put("name", poc.getName());
        view.put("request_raw", poc.getRequestRaw());
        view.put("response_raw", poc.getResponseRaw());
        view.put("reproduce_steps", poc.getReproduceSteps());
        view.put("expected_result", poc.getExpectedResult());
        view.put("evidence_ids", readValue(poc.getEvidenceIds(), List.of()));
        view.put("confidence", poc.getConfidence());
        view.put("verified", poc.getVerified() == null ? 0 : poc.getVerified());
        view.put("created_at", poc.getCreatedAt());
        return view;
    }

    private TaskRecord requireTask(String taskId) {
        TaskRecord task = taskId == null ? null : taskMapper.selectById(taskId);
        if (task == null) {
            throw new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在");
        }
        return task;
    }

    private List<String> requireOwnedEvidence(String taskId, Object raw) {
        List<String> ids = new ArrayList<>();
        if (!(raw instanceof List<?> list)) {
            return ids;
        }
        for (Object item : list) {
            if (item == null || String.valueOf(item).isBlank()) {
                continue;
            }
            String id = String.valueOf(item);
            TaskEvidenceRecord evidence = evidenceMapper.selectById(id);
            if (evidence == null || !taskId.equals(evidence.getTaskId())) {
                throw new BusinessException(ErrorCode.PARAM_ERROR, "evidence 不存在或不属于当前任务");
            }
            if (!ids.contains(id)) {
                ids.add(id);
            }
        }
        return ids;
    }

    private String normalize(String value, List<String> allowed, String fallback, String field) {
        if (value == null || value.isBlank()) {
            return fallback;
        }
        String normalized = value.trim().toLowerCase(Locale.ROOT);
        if (!allowed.contains(normalized)) {
            throw new BusinessException(ErrorCode.PARAM_ERROR,
                    field + " 只允许 " + allowed + "，收到：" + value);
        }
        return normalized;
    }

    private String text(Map<String, Object> body, String... keys) {
        if (body == null) {
            return null;
        }
        for (String key : keys) {
            Object value = body.get(key);
            if (value != null) {
                return String.valueOf(value);
            }
        }
        return null;
    }

    private boolean boolInt(Map<String, Object> body, String key) {
        if (body == null || body.get(key) == null) {
            return false;
        }
        Object value = body.get(key);
        if (value instanceof Boolean bool) {
            return bool;
        }
        if (value instanceof Number number) {
            return number.intValue() == 1;
        }
        String text = String.valueOf(value).trim().toLowerCase(Locale.ROOT);
        return "1".equals(text) || "true".equals(text) || "yes".equals(text);
    }

    private Object readValue(String json, Object fallback) {
        if (json == null || json.isBlank()) {
            return fallback;
        }
        try {
            Object parsed = JSON.readValue(json, Object.class);
            return parsed == null ? fallback : parsed;
        } catch (Exception ignored) {
            return fallback;
        }
    }

    private String write(Object value) {
        try {
            return JSON.writeValueAsString(value);
        } catch (JsonProcessingException e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "PoC 数据序列化失败");
        }
    }

    /** 解析后的可复现请求。 */
    private record PocRequest(String method, URI uri, Map<String, String> headers, String body) {
    }
}
