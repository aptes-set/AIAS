package com.sentinel.sentinel_x.task;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.entity.TaskAttemptRecord;
import com.sentinel.sentinel_x.entity.TaskClaimRecord;
import com.sentinel.sentinel_x.entity.TaskContextRecord;
import com.sentinel.sentinel_x.entity.TaskEventRecord;
import com.sentinel.sentinel_x.entity.TaskEvidenceRecord;
import com.sentinel.sentinel_x.entity.TaskExperimentRecord;
import com.sentinel.sentinel_x.entity.TaskFindingRecord;
import com.sentinel.sentinel_x.entity.TaskPocRecord;
import com.sentinel.sentinel_x.entity.TaskRecord;
import com.sentinel.sentinel_x.entity.TaskReportRecord;
import com.sentinel.sentinel_x.entity.TaskScopeRecord;
import com.sentinel.sentinel_x.entity.TaskTreeRecord;
import com.sentinel.sentinel_x.mapper.TaskAttemptRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskClaimRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskContextRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskEventRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskEvidenceRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskExperimentRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskFindingRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskPocRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskReportRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskScopeRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskTreeRecordMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;

/**
 * P5 报告定稿器（确定性、离线可用，不依赖 LLM）。
 *
 * <p>契约 P5-P6-P12A-CONTRACT §3：九段固定中文标题，正文**只**来自
 * {@code task / task_scope / task_context / task_tree / task_attempt /
 * task_evidence / task_finding / task_poc / task_claim / task_experiment}；
 * 明确禁止把 {@code task_event.type='thinking'} 写进正文。</p>
 *
 * <p>幂等：{@code task_report.uk_report_task(task_id)} 是唯一锚点。
 * 同一任务重复 finalize 返回同一个 {@code report_id}；只有
 * {@code regenerate=true}（或 AI 送来的 markdown 确实变化）才重写内容，
 * 且 {@code report_version} 递增，{@code report_id} 不变。</p>
 *
 * <p>事务：每次 finalize 走独立 {@code REQUIRES_NEW} 事务 + 3 次重试。
 * 调用方（任务终态流转）必须吞掉报告异常——报告失败不能让任务卡在 finalizing，
 * 这是契约里“绝不因报告失败回滚任务终态”的落点。</p>
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class ReportFinalizerService {

    public static final int SECTION_COUNT = 9;
    public static final int REPORT_VERSION_BASE = 100;
    public static final int MAX_ATTEMPTS = 3;

    /** 九段固定标题（顺序与契约 §3 完全一致，PDF 校验按这些标题抽文本）。 */
    public static final List<String> SECTION_TITLES = List.of(
            "一、执行摘要",
            "二、范围与授权",
            "三、运行策略与预算",
            "四、攻击面与目标模型",
            "五、发现详情",
            "六、攻击链",
            "七、证据链附录",
            "八、风险与修复建议",
            "九、结论与后续动作"
    );

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final DateTimeFormatter TIME = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");
    private static final int EVIDENCE_PREVIEW_CHARS = 320;
    private static final int MAX_LINES = 60;

    private final TaskRecordMapper taskMapper;
    private final TaskScopeRecordMapper scopeMapper;
    private final TaskContextRecordMapper contextMapper;
    private final TaskTreeRecordMapper treeMapper;
    private final TaskAttemptRecordMapper attemptMapper;
    private final TaskEvidenceRecordMapper evidenceMapper;
    private final TaskFindingRecordMapper findingMapper;
    private final TaskPocRecordMapper pocMapper;
    private final TaskClaimRecordMapper claimMapper;
    private final TaskExperimentRecordMapper experimentMapper;
    private final TaskReportRecordMapper reportMapper;
    private final TaskEventAppender eventAppender;
    private final PlatformTransactionManager transactionManager;

    // ------------------------------------------------------------------ public API

    /**
     * 公开侧（用户手动出报告）：任何状态可用。
     *
     * @param regenerate true = 用当前数据重写（report_id 不变、版本 +1）；false = 已有则直接返回
     */
    public Map<String, Object> finalizeForUser(String taskId, String reason, boolean regenerate) {
        TaskRecord task = requireTask(taskId);
        TaskReportRecord existing = findReport(taskId);
        if (existing != null && !regenerate) {
            return result(existing, false);
        }
        String kind = decideKind(task, reason);
        Map<String, Object> finalized = finalizeWithRetry(task, kind, null, null, reason, regenerate);
        emitFinalizedEvent(taskId, finalized);
        return finalized;
    }

    /**
     * 内部侧（AI finalize）：{@code {kind, markdown, five_lens, reason}} 幂等。
     * markdown 与已落库内容一致 → 不重写、不写事件，返回同一 report_id。
     */
    public Map<String, Object> finalizeFromAi(String taskId, String kind, String markdown,
                                              Map<String, Object> fiveLens, String reason) {
        TaskRecord task = requireTask(taskId);
        String normalizedKind = normalizeKind(kind, task, reason);
        TaskReportRecord existing = findReport(taskId);
        if (existing != null
                && markdown != null && !markdown.isBlank()
                && markdown.equals(existing.getContent())
                && normalizedKind.equals(existing.getKind())) {
            return result(existing, false);
        }
        Map<String, Object> finalized =
                finalizeWithRetry(task, normalizedKind, markdown, fiveLens, reason, true);
        emitFinalizedEvent(taskId, finalized);
        return finalized;
    }

    /**
     * 任务终态流程里调用；本方法不写 task_event，由调用方在**自己的事务**里写
     * {@code report_finalized}——否则 REQUIRES_NEW 与调用方刚插入的 task_event
     * 会在 (task_id, seq) 唯一索引上互相等锁。
     */
    public Map<String, Object> finalizeForTerminalTask(TaskRecord task, String reason) {
        String kind = decideTerminalKind(reason);
        return finalizeWithRetry(task, kind, null, null, reason, false);
    }

    /** 读报告视图（含 P5 字段）；没有报告时返回 null。 */
    public TaskReportRecord findReport(String taskId) {
        QueryWrapper<TaskReportRecord> query = new QueryWrapper<>();
        query.eq("task_id", taskId).last("LIMIT 1");
        return reportMapper.selectOne(query);
    }

    public Map<String, Object> view(TaskReportRecord record) {
        return result(record, false);
    }

    // ------------------------------------------------------------------ finalize core

    private Map<String, Object> finalizeWithRetry(TaskRecord task, String kind, String aiMarkdown,
                                                  Map<String, Object> aiFiveLens,
                                                  String reason, boolean rewrite) {
        RuntimeException last = null;
        for (int attempt = 1; attempt <= MAX_ATTEMPTS; attempt++) {
            try {
                return inNewTransaction(() ->
                        doFinalize(task, kind, aiMarkdown, aiFiveLens, reason, rewrite));
            } catch (RuntimeException e) {
                last = e;
                log.warn("报告定稿失败 taskId={} attempt={}/{}: {}",
                        task.getId(), attempt, MAX_ATTEMPTS, e.toString());
                sleepQuietly(80L * attempt);
            }
        }
        throw last == null
                ? new BusinessException(ErrorCode.SYSTEM_ERROR, "报告生成失败")
                : last;
    }

    private <T> T inNewTransaction(java.util.function.Supplier<T> body) {
        TransactionTemplate template = new TransactionTemplate(transactionManager);
        template.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        return template.execute(status -> body.get());
    }

    private Map<String, Object> doFinalize(TaskRecord task, String kind, String aiMarkdown,
                                           Map<String, Object> aiFiveLens,
                                           String reason, boolean rewrite) {
        String taskId = task.getId();
        Inputs inputs = loadInputs(task);

        TaskReportRecord existing = findReport(taskId);
        String markdown;
        Map<String, Object> fiveLens;
        List<Map<String, Object>> sections;

        if (aiMarkdown != null && !aiMarkdown.isBlank()) {
            markdown = aiMarkdown;
            fiveLens = aiFiveLens == null || aiFiveLens.isEmpty()
                    ? buildFiveLens(inputs) : new LinkedHashMap<>(aiFiveLens);
            sections = buildSections(markdown);
        } else {
            markdown = renderMarkdown(inputs, kind, reason);
            fiveLens = buildFiveLens(inputs);
            sections = buildSections(markdown);
        }

        boolean sameAsExisting = existing != null
                && markdown.equals(existing.getContent())
                && kind.equals(existing.getKind());
        if (sameAsExisting && !rewrite) {
            return result(existing, false);
        }

        LocalDateTime now = LocalDateTime.now();
        TaskReportRecord saved;
        boolean created = existing == null;
        if (created) {
            saved = new TaskReportRecord();
            saved.setId(UUID.randomUUID().toString());
            saved.setTaskId(taskId);
            saved.setKind(kind);
            saved.setContent(markdown);
            saved.setFiveLens(write(fiveLens));
            saved.setSections(write(sections));
            saved.setReportVersion(REPORT_VERSION_BASE);
            saved.setFinalReason(reason);
            saved.setCreatedAt(now);
            saved.setUpdatedAt(now);
            try {
                reportMapper.insert(saved);
            } catch (DuplicateKeyException raced) {
                // 并发 finalize：uk_report_task 兜底，读回已有行并走更新分支
                TaskReportRecord racedRow = findReport(taskId);
                if (racedRow == null) {
                    throw raced;
                }
                saved = racedRow;
                int version = racedRow.getReportVersion() == null
                        ? REPORT_VERSION_BASE : racedRow.getReportVersion();
                saved.setKind(kind);
                saved.setContent(markdown);
                saved.setFiveLens(write(fiveLens));
                saved.setSections(write(sections));
                saved.setReportVersion(version + 1);
                saved.setFinalReason(reason);
                saved.setUpdatedAt(now);
                reportMapper.updateById(saved);
            }
        } else {
            saved = existing;
            int version = existing.getReportVersion() == null
                    ? REPORT_VERSION_BASE : existing.getReportVersion();
            saved.setKind(kind);
            saved.setContent(markdown);
            saved.setFiveLens(write(fiveLens));
            saved.setSections(write(sections));
            saved.setReportVersion(version + 1);
            saved.setFinalReason(reason);
            saved.setUpdatedAt(now);
            reportMapper.updateById(saved);
        }

        log.info("报告定稿 taskId={} reportId={} kind={} version={} sections={}",
                taskId, saved.getId(), kind, saved.getReportVersion(), SECTION_COUNT);
        return result(saved, true);
    }

    /** 公开侧/内部侧（无外层事务）写 report_finalized 事件。 */
    private void emitFinalizedEvent(String taskId, Map<String, Object> finalized) {
        if (!Boolean.TRUE.equals(finalized.get("regenerated"))) {
            return;
        }
        Object version = finalized.get("report_version");
        eventAppender.append(taskId, "report_finalized", Map.of(
                "kind", finalized.get("kind") == null ? "" : finalized.get("kind"),
                "report_id", finalized.get("report_id") == null ? "" : finalized.get("report_id"),
                "section_count", SECTION_COUNT,
                "final_reason", finalized.get("final_reason") == null
                        ? "" : finalized.get("final_reason"),
                "report_version", version == null ? REPORT_VERSION_BASE : version
        ));
    }

    // ------------------------------------------------------------------ nine sections

    private String renderMarkdown(Inputs in, String kind, String reason) {
        StringBuilder out = new StringBuilder(8192);
        TaskRecord task = in.task;

        out.append("# 渗透测试报告\n\n");
        out.append("- 任务：").append(task.getId()).append("\n");
        out.append("- 目标：").append(nz(task.getTargetUrl())).append("\n");
        out.append("- 模式：").append(nz(task.getMode())).append("\n");
        out.append("- 状态：").append(nz(task.getState())).append("\n");
        out.append("- 报告类型：").append(kind).append("\n");
        out.append("- 生成时间：").append(TIME.format(LocalDateTime.now())).append("\n\n");
        out.append("> 本报告由 TaskRuntime 持久化数据确定性生成（不调用 LLM）：")
                .append("证据 ").append(in.evidences.size())
                .append(" 条 / 发现 ").append(in.findings.size())
                .append(" 条 / PoC ").append(in.pocs.size())
                .append(" 条 / 断言 ").append(in.claims.size())
                .append(" 条 / 实验 ").append(in.experiments.size()).append(" 条。\n\n");

        section0(out, in, kind, reason);
        section1(out, in);
        section2(out, in);
        section3(out, in);
        section4(out, in);
        section5(out, in);
        section6(out, in);
        section7(out, in);
        section8(out, in, kind, reason);
        return out.toString();
    }

    private void section0(StringBuilder out, Inputs in, String kind, String reason) {
        out.append("## ").append(SECTION_TITLES.get(0)).append("\n\n");
        long confirmed = in.findings.stream()
                .filter(f -> "confirmed".equals(f.getStatus())).count();
        long verifiedPocs = in.pocs.stream().filter(p -> isVerified(p)).count();
        out.append("- 判定：").append("final".equals(kind) ? "已形成结论（final）" : "未完成结论（incomplete）")
                .append("\n");
        out.append("- 原因：").append(nz(reason == null ? in.task.getFinalizeReason() : reason)).append("\n");
        out.append("- 任务状态：").append(nz(in.task.getState()))
                .append("；停止请求：").append(in.task.getStopRequested() != null
                        && in.task.getStopRequested() == 1 ? "是" : "否").append("\n");
        out.append("- 已确认发现：").append(confirmed).append(" 条；PoC：").append(in.pocs.size())
                .append(" 条（verified ").append(verifiedPocs).append(" 条）\n");
        out.append("- 证据 / 尝试：").append(in.evidences.size()).append(" / ")
                .append(in.attempts.size()).append("\n");
        if (in.task.getStartedAt() != null) {
            out.append("- 开始时间：").append(TIME.format(in.task.getStartedAt())).append("\n");
        }
        if (in.task.getFinishedAt() != null) {
            out.append("- 结束时间：").append(TIME.format(in.task.getFinishedAt())).append("\n");
        }
        out.append("\n");
    }

    private void section1(StringBuilder out, Inputs in) {
        out.append("## ").append(SECTION_TITLES.get(1)).append("\n\n");
        Map<String, Object> scope = in.scope;
        Object authorizationRef = scope.get("authorization_ref");
        out.append("- 授权参考（authorization_ref）：")
                .append(authorizationRef == null || String.valueOf(authorizationRef).isBlank()
                        ? "insufficient_data（任务创建时未提供）" : String.valueOf(authorizationRef))
                .append("\n");
        out.append("- 只读模式：").append(in.readOnly ? "是" : "否").append("\n");
        out.append("- 范围快照（task_scope.scope）：\n\n");
        if (scope.isEmpty()) {
            out.append("```text\ninsufficient_data\n```\n\n");
        } else {
            out.append("```json\n").append(pretty(scope)).append("\n```\n\n");
        }
        Map<String, Object> runPolicy = asMap(in.context.get("run_policy"));
        out.append("- RunPolicy 快照（task_context.context.run_policy）：\n\n");
        if (runPolicy.isEmpty()) {
            out.append("```text\ninsufficient_data（worker 未上报 run_policy；预算见第三段）\n```\n\n");
        } else {
            out.append("```json\n").append(pretty(runPolicy)).append("\n```\n\n");
        }
        out.append("- 模式与工具锁：mode=").append(nz(in.task.getMode()))
                .append("；tool_lock=").append(nz(runPolicy.get("tool_lock")))
                .append("；read_only=").append(in.readOnly).append("\n\n");
    }

    private void section2(StringBuilder out, Inputs in) {
        out.append("## ").append(SECTION_TITLES.get(2)).append("\n\n");
        Map<String, Object> budget = asMap(in.context.get("budget"));
        if (budget.isEmpty() && in.context.isEmpty()) {
            out.append("insufficient_data（task_context 尚未写入）\n\n");
            return;
        }
        long stepsLimit = num(budget.get("steps_limit"), -1);
        long secondsLimit = num(budget.get("seconds_limit"), -1);
        long tokensLimit = num(budget.get("tokens_limit"), -1);
        out.append("| 项 | 预算 | 实际 | 余量 |\n");
        out.append("|---|---|---|---|\n");
        out.append("| steps | ").append(cell(stepsLimit)).append(" | ").append(in.steps)
                .append(" | ").append(stepsLimit < 0 ? "unknown" : (stepsLimit - in.steps)).append(" |\n");
        out.append("| seconds | ").append(cell(secondsLimit)).append(" | ").append(in.seconds)
                .append(" | ").append(secondsLimit < 0 ? "unknown" : (secondsLimit - in.seconds)).append(" |\n");
        out.append("| tokens | ").append(cell(tokensLimit)).append(" | ").append(in.tokens)
                .append(" | ").append(tokensLimit < 0 ? "unknown" : (tokensLimit - in.tokens)).append(" |\n\n");
        out.append("- 最近一次上下文更新：").append(nz(in.contextUpdatedAt)).append("\n");
        Object extendedAt = budget.get("extended_at");
        if (extendedAt != null) {
            out.append("- 预算曾被用户续期（resume）：").append(extendedAt).append("\n");
        }
        out.append("\n");
    }

    private void section3(StringBuilder out, Inputs in) {
        out.append("## ").append(SECTION_TITLES.get(3)).append("\n\n");
        Map<String, Object> target = asMap(in.tree.get("target"));
        if (target.isEmpty()) {
            out.append("- 目标模型：insufficient_data（task_tree.target 为空）\n\n");
        } else {
            out.append("- url：").append(nz(target.get("url"))).append("\n");
            appendList(out, "tech_stack", target.get("tech_stack"));
            appendList(out, "actors", target.get("actors"));
            appendList(out, "objects", target.get("objects"));
            appendList(out, "workflows", target.get("workflows"));
            appendList(out, "trust_boundaries", target.get("trust_boundaries"));
            appendList(out, "attack_surface", target.get("attack_surface"));
            Object updatedAt = target.get("updated_at");
            if (updatedAt != null) {
                out.append("- 目标模型更新时间：").append(updatedAt).append("\n");
            }
            out.append("\n");
        }
        List<Map<String, Object>> open = new ArrayList<>();
        for (Map<String, Object> h : listOfMaps(in.tree.get("hypotheses"))) {
            String status = String.valueOf(h.get("status"));
            if ("open".equals(status) || "verifying".equals(status)) {
                open.add(h);
            }
        }
        out.append("### 已开假设（open / verifying，").append(open.size()).append(" 条）\n\n");
        if (open.isEmpty()) {
            out.append("insufficient_data\n\n");
            return;
        }
        for (Map<String, Object> h : open) {
            out.append("- `").append(shortId(h.get("id"))).append("` · ")
                    .append(nz(h.get("dimension"))).append(" · ")
                    .append(nz(h.get("claim"))).append("（confidence=")
                    .append(nz(h.get("confidence"))).append("）\n");
        }
        out.append("\n");
    }

    private void section4(StringBuilder out, Inputs in) {
        out.append("## ").append(SECTION_TITLES.get(4)).append("\n\n");
        if (in.findings.isEmpty()) {
            out.append("insufficient_data（task_finding 为空；未验证假设不写成 confirmed）\n\n");
            return;
        }
        Map<String, TaskPocRecord> pocById = new LinkedHashMap<>();
        for (TaskPocRecord poc : in.pocs) {
            pocById.put(poc.getId(), poc);
        }
        int index = 1;
        for (TaskFindingRecord finding : in.findings) {
            out.append("### F").append(index++).append(" · ").append(nz(finding.getTitle()))
                    .append("（").append(nz(finding.getSeverity())).append(" / ")
                    .append(nz(finding.getStatus())).append("）\n\n");
            out.append("- finding_id：").append(nz(finding.getId())).append("\n");
            out.append("- hypothesis_id：").append(nz(finding.getHypothesisId())).append("\n");
            out.append("- poc_id：").append(nz(finding.getPocId())).append("\n");
            out.append("- evidence_ids：").append(nz(readValue(finding.getEvidenceIds(), List.of())))
                    .append("\n");
            TaskPocRecord poc = finding.getPocId() == null ? null : pocById.get(finding.getPocId());
            if (poc == null) {
                out.append("- PoC：insufficient_data（该发现没有关联 PoC）\n\n");
                continue;
            }
            out.append("- PoC 名称：").append(nz(poc.getName())).append("\n");
            out.append("- verified：").append(isVerified(poc) ? "1（已复现）" : "0（未复现）").append("\n");
            out.append("- confidence：").append(nz(poc.getConfidence())).append("\n");
            out.append("- 请求（request_raw）：\n\n```http\n")
                    .append(truncate(nz(poc.getRequestRaw()), 2000)).append("\n```\n\n");
            out.append("- 响应（response_raw）：\n\n```http\n")
                    .append(truncate(nz(poc.getResponseRaw()), 2000)).append("\n```\n\n");
            out.append("- 复现步骤：").append(nz(poc.getReproduceSteps())).append("\n");
            out.append("- 预期结果：").append(nz(poc.getExpectedResult())).append("\n");
            out.append("- PoC evidence_ids：").append(nz(readValue(poc.getEvidenceIds(), List.of())))
                    .append("\n\n");
        }
    }

    private void section5(StringBuilder out, Inputs in) {
        out.append("## ").append(SECTION_TITLES.get(5)).append("\n\n");
        List<Map<String, Object>> edges = new ArrayList<>();
        for (Map<String, Object> edge : listOfMaps(in.tree.get("edges"))) {
            if ("confirmed".equals(String.valueOf(edge.get("status")))) {
                edges.add(edge);
            }
        }
        if (edges.isEmpty()) {
            out.append("insufficient_data（task_tree.edges 中没有 status=confirmed 的攻击链边）\n\n");
            return;
        }
        out.append("| # | from | to | type | precondition | effect |\n");
        out.append("|---|---|---|---|---|---|\n");
        int i = 1;
        for (Map<String, Object> edge : edges) {
            out.append("| ").append(i++).append(" | `").append(shortId(edge.get("from")))
                    .append("` | `").append(shortId(edge.get("to"))).append("` | ")
                    .append(nz(edge.get("type"))).append(" | ").append(oneLine(edge.get("precondition")))
                    .append(" | ").append(oneLine(edge.get("effect"))).append(" |\n");
        }
        out.append("\n");
    }

    private void section6(StringBuilder out, Inputs in) {
        out.append("## ").append(SECTION_TITLES.get(6)).append("\n\n");
        out.append("### 尝试（task_attempt，共 ").append(in.attempts.size()).append(" 条）\n\n");
        if (in.attempts.isEmpty()) {
            out.append("insufficient_data\n\n");
        } else {
            out.append("| attempt_id | tool | status | hypothesis | created_at |\n");
            out.append("|---|---|---|---|---|\n");
            int shown = 0;
            for (TaskAttemptRecord attempt : in.attempts) {
                if (shown++ >= MAX_LINES) {
                    out.append("| … | … | … | … | 已截断 |\n");
                    break;
                }
                out.append("| `").append(nz(attempt.getId())).append("` | ")
                        .append(nz(attempt.getTool())).append(" | ").append(nz(attempt.getStatus()))
                        .append(" | `").append(shortId(attempt.getHypothesisId())).append("` | ")
                        .append(attempt.getCreatedAt() == null ? "" : TIME.format(attempt.getCreatedAt()))
                        .append(" |\n");
            }
            out.append("\n");
        }

        out.append("### 证据（task_evidence，共 ").append(in.evidences.size()).append(" 条）\n\n");
        if (in.evidences.isEmpty()) {
            out.append("insufficient_data\n\n");
            return;
        }
        out.append("| evidence_id | type | source | summary | created_at |\n");
        out.append("|---|---|---|---|---|\n");
        int shown = 0;
        for (TaskEvidenceRecord evidence : in.evidences) {
            if (shown++ >= MAX_LINES) {
                out.append("| … | … | … | … | 已截断 |\n");
                break;
            }
            out.append("| `").append(nz(evidence.getId())).append("` | ")
                    .append(nz(evidence.getEvidenceType())).append(" | ")
                    .append(oneLine(evidence.getSource())).append(" | ")
                    .append(oneLine(evidence.getSummary())).append(" | ")
                    .append(evidence.getCreatedAt() == null ? "" : TIME.format(evidence.getCreatedAt()))
                    .append(" |\n");
        }
        out.append("\n### 抽样 payload（前 3 条，单条 ≤ ")
                .append(EVIDENCE_PREVIEW_CHARS).append(" 字符）\n\n");
        int sampled = 0;
        for (TaskEvidenceRecord evidence : in.evidences) {
            if (sampled++ >= 3) {
                break;
            }
            out.append("- `").append(nz(evidence.getId())).append("`（")
                    .append(nz(evidence.getEvidenceType())).append("）：\n\n```json\n")
                    .append(truncate(nz(evidence.getPayload()), EVIDENCE_PREVIEW_CHARS))
                    .append("\n```\n");
        }
        out.append("\n");
    }

    private void section7(StringBuilder out, Inputs in) {
        out.append("## ").append(SECTION_TITLES.get(7)).append("\n\n");
        if (in.findings.isEmpty()) {
            out.append("insufficient_data（没有 finding，无法给出按严重度的修复建议）\n\n");
            return;
        }
        Map<String, List<TaskFindingRecord>> bySeverity = new LinkedHashMap<>();
        for (String severity : List.of("critical", "high", "medium", "low", "info")) {
            bySeverity.put(severity, new ArrayList<>());
        }
        for (TaskFindingRecord finding : in.findings) {
            String severity = finding.getSeverity() == null
                    ? "info" : finding.getSeverity().toLowerCase(Locale.ROOT);
            bySeverity.computeIfAbsent(severity, k -> new ArrayList<>()).add(finding);
        }
        for (Map.Entry<String, List<TaskFindingRecord>> entry : bySeverity.entrySet()) {
            if (entry.getValue().isEmpty()) {
                continue;
            }
            out.append("### ").append(entry.getKey()).append("（").append(entry.getValue().size())
                    .append(" 条）\n\n");
            for (TaskFindingRecord finding : entry.getValue()) {
                out.append("- ").append(nz(finding.getTitle())).append("：")
                        .append(fixAdvice(entry.getKey(), finding)).append("\n");
            }
            out.append("\n");
        }
    }

    private void section8(StringBuilder out, Inputs in, String kind, String reason) {
        out.append("## ").append(SECTION_TITLES.get(8)).append("\n\n");
        out.append("- 判定：").append(kind).append("\n");
        out.append("- 原因：").append(nz(reason == null ? in.task.getFinalizeReason() : reason)).append("\n");
        if ("final".equals(kind)) {
            out.append("- 结论：证据链已闭合到可复现 PoC，结论可作为最终报告交付。\n");
        } else {
            out.append("- 结论：证据链未闭合（未完成 / 预算耗尽 / 用户停止），")
                    .append("报告只反映已落库事实，不把未验证假设写成 confirmed。\n");
        }

        List<String> nextSteps = new ArrayList<>();
        for (Map<String, Object> h : listOfMaps(in.tree.get("hypotheses"))) {
            String status = String.valueOf(h.get("status"));
            if ("open".equals(status) || "verifying".equals(status)) {
                nextSteps.add("继续验证假设 `" + shortId(h.get("id")) + "`：" + nz(h.get("claim")));
            }
        }
        for (TaskFindingRecord finding : in.findings) {
            if ("confirmed".equals(finding.getStatus()) && finding.getPocId() == null) {
                nextSteps.add("为 confirmed finding `" + shortId(finding.getId())
                        + "` 补一条 verified PoC（P5-05 门禁要求）");
            }
        }
        if (in.pocs.stream().noneMatch(this::isVerified)) {
            nextSteps.add("当前没有 verified=1 的 PoC：需要真实复现一次并把 verified 置 1");
        }
        if (nextSteps.isEmpty()) {
            nextSteps.add("无需追加动作；按修复建议处置后复测");
        }
        out.append("- 后续动作：\n");
        for (String step : nextSteps) {
            out.append("  - ").append(step).append("\n");
        }
        out.append("\n");
    }

    // ------------------------------------------------------------------ five lens

    private Map<String, Object> buildFiveLens(Inputs in) {
        Map<String, Object> target = asMap(in.tree.get("target"));
        List<String> allEvidence = new ArrayList<>();
        for (TaskEvidenceRecord evidence : in.evidences) {
            allEvidence.add(evidence.getId());
        }

        Map<String, Object> attackSurface = lens(
                nonEmptyList(target.get("attack_surface")) || !allEvidence.isEmpty()
                        ? "partial" : "insufficient_data",
                head(allEvidence, 5),
                nonEmptyList(target.get("attack_surface")) ? 0.6 : 0.3);

        List<String> httpEvidence = new ArrayList<>();
        boolean httpAttempt = false;
        for (TaskAttemptRecord attempt : in.attempts) {
            String tool = attempt.getTool() == null ? "" : attempt.getTool().toLowerCase(Locale.ROOT);
            if (tool.contains("http") || tool.contains("curl") || tool.contains("request")
                    || tool.contains("replay")) {
                httpAttempt = true;
            }
        }
        for (TaskEvidenceRecord evidence : in.evidences) {
            String type = evidence.getEvidenceType() == null
                    ? "" : evidence.getEvidenceType().toLowerCase(Locale.ROOT);
            if (type.contains("http") || type.contains("request") || type.contains("response")) {
                httpEvidence.add(evidence.getId());
            }
        }
        Map<String, Object> dataflow = lens(
                httpAttempt || !httpEvidence.isEmpty() ? "partial" : "insufficient_data",
                head(httpEvidence, 5),
                httpEvidence.isEmpty() ? 0.25 : 0.5);

        List<String> codeEvidence = new ArrayList<>();
        for (TaskEvidenceRecord evidence : in.evidences) {
            String type = evidence.getEvidenceType() == null
                    ? "" : evidence.getEvidenceType().toLowerCase(Locale.ROOT);
            if (type.contains("js") || type.contains("code") || type.contains("graphql")
                    || type.contains("jwt") || type.contains("source")) {
                codeEvidence.add(evidence.getId());
            }
        }
        Map<String, Object> codeAudit = lens(
                codeEvidence.isEmpty() ? "insufficient_data" : "partial",
                head(codeEvidence, 5),
                codeEvidence.isEmpty() ? 0.2 : 0.45);

        int businessHypotheses = 0;
        for (Map<String, Object> h : listOfMaps(in.tree.get("hypotheses"))) {
            if ("business".equals(String.valueOf(h.get("dimension")))) {
                businessHypotheses++;
            }
        }
        Map<String, Object> business = lens(
                businessHypotheses > 0 ? "partial" : "insufficient_data",
                head(allEvidence, 3),
                businessHypotheses > 0 ? 0.4 : 0.2);

        long confirmedFindings = in.findings.stream()
                .filter(f -> "confirmed".equals(f.getStatus())).count();
        long verifiedPocs = in.pocs.stream().filter(this::isVerified).count();
        String chainVerdict;
        if (verifiedPocs > 0 && confirmedFindings > 0) {
            chainVerdict = "confirmed";
        } else if (!allEvidence.isEmpty() || confirmedFindings > 0) {
            chainVerdict = "partial";
        } else {
            chainVerdict = "insufficient_data";
        }
        Map<String, Object> evidenceChain = lens(chainVerdict, head(allEvidence, 10),
                Math.min(0.9, 0.2 + 0.2 * verifiedPocs + 0.1 * confirmedFindings));

        Map<String, Object> five = new LinkedHashMap<>();
        five.put("attack_surface", attackSurface);
        five.put("dataflow", dataflow);
        five.put("code_audit", codeAudit);
        five.put("business", business);
        five.put("evidence_chain", evidenceChain);
        return five;
    }

    private Map<String, Object> lens(String verdict, List<String> evidenceIds, double confidence) {
        Map<String, Object> lens = new LinkedHashMap<>();
        lens.put("verdict", verdict);
        lens.put("evidence_ids", evidenceIds);
        lens.put("confidence", Math.round(confidence * 100.0) / 100.0);
        return lens;
    }

    // ------------------------------------------------------------------ inputs

    private Inputs loadInputs(TaskRecord task) {
        String taskId = task.getId();
        Inputs in = new Inputs();
        in.task = task;

        TaskScopeRecord scope = scopeMapper.selectById(taskId);
        in.scope = scope == null ? Map.of() : asMap(readValue(scope.getScope(), Map.of()));
        in.readOnly = scope != null && scope.getReadOnly() != null && scope.getReadOnly() == 1;

        TaskContextRecord context = contextMapper.selectById(taskId);
        if (context == null) {
            in.context = Map.of();
            in.steps = 0;
            in.seconds = 0;
            in.tokens = 0L;
        } else {
            in.context = asMap(readValue(context.getContext(), Map.of()));
            in.steps = context.getSteps() == null ? 0 : context.getSteps();
            in.seconds = context.getSecondsSpent() == null ? 0 : context.getSecondsSpent();
            in.tokens = context.getTokensSpent() == null ? 0L : context.getTokensSpent();
            in.contextUpdatedAt = context.getUpdatedAt() == null
                    ? "" : TIME.format(context.getUpdatedAt());
        }

        TaskTreeRecord tree = treeMapper.selectById(taskId);
        in.tree = tree == null ? Map.of() : asMap(readValue(tree.getTree(), Map.of()));

        in.attempts = attemptMapper.selectList(orderQuery("task_id", taskId, "created_at"));
        in.evidences = evidenceMapper.selectList(orderQuery("task_id", taskId, "created_at"));
        in.findings = findingMapper.selectList(orderQuery("task_id", taskId, "created_at"));
        in.pocs = pocMapper.selectList(orderQuery("task_id", taskId, "created_at"));
        in.claims = claimMapper.selectList(orderQuery("task_id", taskId, "created_at"));
        in.experiments = experimentMapper.selectList(orderQuery("task_id", taskId, "created_at"));
        return in;
    }

    private <T> QueryWrapper<T> orderQuery(String column, String value, String orderBy) {
        QueryWrapper<T> query = new QueryWrapper<>();
        query.eq(column, value).orderByAsc(orderBy);
        return query;
    }

    // ------------------------------------------------------------------ helpers

    private String decideKind(TaskRecord task, String reason) {
        String reasonLower = (reason == null ? "" : reason).toLowerCase(Locale.ROOT);
        if (reasonLower.contains("ready_to_report")) {
            return "final";
        }
        for (String marker : List.of("stop", "budget", "timeout", "fail", "abort", "cancel")) {
            if (reasonLower.contains(marker)) {
                return "incomplete";
            }
        }
        return hasFinalEvidence(task.getId()) ? "final" : "incomplete";
    }

    /**
     * 终态流程（stop / runtime finalize）的判定：契约 §3 明确 stop/超时/失败/预算耗尽
     * 一律 {@code incomplete}，只有模型上报 {@code ready_to_report} 才算 final。
     * 不能因为“碰巧有 confirmed finding”就升格成 final——任务是被停掉的。
     */
    private String decideTerminalKind(String reason) {
        String reasonLower = (reason == null ? "" : reason).toLowerCase(Locale.ROOT);
        return reasonLower.contains("ready_to_report") ? "final" : "incomplete";
    }

    private boolean hasFinalEvidence(String taskId) {
        QueryWrapper<TaskPocRecord> pocQuery = new QueryWrapper<>();
        pocQuery.eq("task_id", taskId).eq("verified", 1);
        if (pocMapper.selectCount(pocQuery) > 0) {
            return true;
        }
        QueryWrapper<TaskFindingRecord> findingQuery = new QueryWrapper<>();
        findingQuery.eq("task_id", taskId).eq("status", "confirmed");
        return findingMapper.selectCount(findingQuery) > 0;
    }

    private String normalizeKind(String kind, TaskRecord task, String reason) {
        String normalized = kind == null ? "" : kind.trim().toLowerCase(Locale.ROOT);
        if ("final".equals(normalized) || "incomplete".equals(normalized)) {
            return normalized;
        }
        return decideKind(task, reason);
    }

    private TaskRecord requireTask(String taskId) {
        TaskRecord task = taskId == null ? null : taskMapper.selectById(taskId);
        if (task == null) {
            throw new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在");
        }
        return task;
    }

    private Map<String, Object> result(TaskReportRecord record, boolean regenerated) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("report_id", record.getId());
        out.put("task_id", record.getTaskId());
        out.put("kind", record.getKind());
        out.put("markdown", record.getContent());
        out.put("content", record.getContent());
        out.put("five_lens", readValue(record.getFiveLens(), Map.of()));
        out.put("sections", readValue(record.getSections(), List.of()));
        out.put("report_version", record.getReportVersion() == null
                ? REPORT_VERSION_BASE : record.getReportVersion());
        out.put("final_reason", record.getFinalReason());
        out.put("created_at", record.getCreatedAt());
        out.put("updated_at", record.getUpdatedAt());
        out.put("regenerated", regenerated);
        return out;
    }

    private List<Map<String, Object>> buildSections(String markdown) {
        List<Map<String, Object>> sections = new ArrayList<>();
        for (int i = 0; i < SECTION_TITLES.size(); i++) {
            String title = SECTION_TITLES.get(i);
            int start = markdown.indexOf("## " + title);
            int next = i + 1 < SECTION_TITLES.size()
                    ? markdown.indexOf("## " + SECTION_TITLES.get(i + 1))
                    : markdown.length();
            int chars = start < 0 ? 0 : Math.max(0, (next < 0 ? markdown.length() : next) - start);
            Map<String, Object> section = new LinkedHashMap<>();
            section.put("no", i + 1);
            section.put("title", title);
            section.put("chars", chars);
            section.put("present", start >= 0);
            sections.add(section);
        }
        return sections;
    }

    private boolean isVerified(TaskPocRecord poc) {
        return poc.getVerified() != null && poc.getVerified() == 1;
    }

    private String fixAdvice(String severity, TaskFindingRecord finding) {
        String base = switch (severity) {
            case "critical" -> "立即修复并临时下线该入口；补齐鉴权/输入校验后按 PoC 复测。";
            case "high" -> "本周内修复；加服务端校验与最小权限，回归 PoC。";
            case "medium" -> "排期修复；补充自动化检测用例，防止回归。";
            default -> "按常规迭代修复；纳入基线扫描。";
        };
        return base + "（finding `" + shortId(finding.getId()) + "`）";
    }

    private List<String> head(List<String> values, int limit) {
        return values.size() <= limit ? new ArrayList<>(values) : new ArrayList<>(values.subList(0, limit));
    }

    private boolean nonEmptyList(Object value) {
        return value instanceof List<?> list && !list.isEmpty();
    }

    private void appendList(StringBuilder out, String label, Object value) {
        if (!(value instanceof List<?> list) || list.isEmpty()) {
            out.append("- ").append(label).append("：insufficient_data\n");
            return;
        }
        List<String> items = new ArrayList<>();
        for (Object item : list) {
            items.add(String.valueOf(item));
        }
        out.append("- ").append(label).append("：").append(String.join("、", items)).append("\n");
    }

    private Map<String, Object> asMap(Object value) {
        if (value instanceof Map<?, ?> map) {
            Map<String, Object> copy = new LinkedHashMap<>();
            for (Map.Entry<?, ?> entry : map.entrySet()) {
                copy.put(String.valueOf(entry.getKey()), entry.getValue());
            }
            return copy;
        }
        return Map.of();
    }

    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> listOfMaps(Object value) {
        if (!(value instanceof List<?> list)) {
            return List.of();
        }
        List<Map<String, Object>> result = new ArrayList<>();
        for (Object item : list) {
            if (item instanceof Map<?, ?> map) {
                Map<String, Object> copy = new LinkedHashMap<>();
                for (Map.Entry<?, ?> entry : map.entrySet()) {
                    copy.put(String.valueOf(entry.getKey()), entry.getValue());
                }
                result.add(copy);
            }
        }
        return result;
    }

    private String shortId(Object value) {
        String id = value == null ? "" : String.valueOf(value);
        return id.length() <= 8 ? id : id.substring(0, 8);
    }

    private String oneLine(Object value) {
        String text = value == null ? "" : String.valueOf(value).replaceAll("\\s+", " ");
        return text.replace("|", "\\|");
    }

    private String truncate(String text, int limit) {
        if (text == null) {
            return "";
        }
        return text.length() <= limit ? text : text.substring(0, limit) + "…";
    }

    private String cell(long value) {
        return value < 0 ? "unknown" : String.valueOf(value);
    }

    private long num(Object value, long fallback) {
        if (value instanceof Number number) {
            return number.longValue();
        }
        try {
            return Long.parseLong(String.valueOf(value));
        } catch (Exception ignored) {
            return fallback;
        }
    }

    private String pretty(Object value) {
        try {
            return JSON.writerWithDefaultPrettyPrinter().writeValueAsString(value);
        } catch (JsonProcessingException e) {
            return String.valueOf(value);
        }
    }

    private String nz(Object value) {
        return value == null ? "" : String.valueOf(value);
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
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "报告数据序列化失败");
        }
    }

    private void sleepQuietly(long millis) {
        try {
            Thread.sleep(millis);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        }
    }

    /** 报告输入快照：一次性读齐九段需要的所有持久化数据。 */
    private static final class Inputs {
        private TaskRecord task;
        private Map<String, Object> scope = Map.of();
        private boolean readOnly;
        private Map<String, Object> context = Map.of();
        private String contextUpdatedAt = "";
        private int steps;
        private int seconds;
        private long tokens;
        private Map<String, Object> tree = Map.of();
        private List<TaskAttemptRecord> attempts = List.of();
        private List<TaskEvidenceRecord> evidences = List.of();
        private List<TaskFindingRecord> findings = List.of();
        private List<TaskPocRecord> pocs = List.of();
        private List<TaskClaimRecord> claims = List.of();
        private List<TaskExperimentRecord> experiments = List.of();
    }
}
