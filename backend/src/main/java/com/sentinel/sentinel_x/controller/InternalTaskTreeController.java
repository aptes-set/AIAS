package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.task.TaskTreeService;
import com.sentinel.sentinel_x.task.TaskVerificationService;
import com.sentinel.sentinel_x.task.RuntimeLedgerService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/internal/v1/tasks")
public class InternalTaskTreeController {

    private final TaskTreeService taskTreeService;
    private final TaskVerificationService taskVerificationService;
    private final RuntimeLedgerService runtimeLedgerService;

    /** Compatibility constructor for controller unit tests that predate the ledger endpoint. */
    public InternalTaskTreeController(TaskTreeService taskTreeService,
                                      TaskVerificationService taskVerificationService) {
        this(taskTreeService, taskVerificationService, null);
    }

    @Autowired
    public InternalTaskTreeController(TaskTreeService taskTreeService,
                                      TaskVerificationService taskVerificationService,
                                      RuntimeLedgerService runtimeLedgerService) {
        this.taskTreeService = taskTreeService;
        this.taskVerificationService = taskVerificationService;
        this.runtimeLedgerService = runtimeLedgerService;
    }

    @GetMapping("/{taskId}/tree")
    public Result<Map<String, Object>> tree(@PathVariable String taskId) {
        return Result.success(taskTreeService.getOrCreate(taskId));
    }

    /** Internal runtime evidence query: same canonical ledger as investigation UI. */
    @GetMapping("/{taskId}/evidence")
    public Result<List<java.util.Map<String, Object>>> evidence(@PathVariable String taskId) {
        return Result.success(runtimeLedgerService.evidence(taskId));
    }

    @GetMapping("/{taskId}/frontier")
    public Result<List<Map<String, Object>>> frontier(@PathVariable String taskId,
                                                      @RequestParam(defaultValue = "5") int limit) {
        return Result.success(taskTreeService.frontier(taskId, limit));
    }

    @PostMapping("/{taskId}/tree/hypothesis")
    public Result<Map<String, Object>> hypothesis(@PathVariable String taskId,
                                                  @RequestBody Map<String, Object> body) {
        if (body == null || body.get("claim") == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "claim 必填");
        }
        return Result.success(taskTreeService.addHypothesis(
                taskId,
                body.get("dimension") == null ? "business" : String.valueOf(body.get("dimension")),
                String.valueOf(body.get("claim")),
                body.get("parent_id") == null ? "" : String.valueOf(body.get("parent_id")),
                body.get("confidence") == null ? 0.5 : Double.parseDouble(String.valueOf(body.get("confidence"))),
                body.get("impact") == null ? 0.6 : Double.parseDouble(String.valueOf(body.get("impact"))),
                body.get("cost") == null ? 0.3 : Double.parseDouble(String.valueOf(body.get("cost"))),
                body.get("precondition") == null ? "" : String.valueOf(body.get("precondition")),
                body.get("effect") == null ? "" : String.valueOf(body.get("effect"))
        ));
    }

    @PostMapping("/{taskId}/tree/target")
    public Result<Map<String, Object>> target(@PathVariable String taskId,
                                              @RequestBody Map<String, Object> body) {
        return Result.success(taskTreeService.updateTargetModel(taskId, body));
    }

    @PostMapping("/{taskId}/tree/evidence")
    public Result<Map<String, Object>> evidence(@PathVariable String taskId,
                                                @RequestBody Map<String, Object> body) {
        return Result.success(taskTreeService.addEvidence(
                taskId,
                body.get("type") == null ? "tool_result" : String.valueOf(body.get("type")),
                body.get("source") == null ? null : String.valueOf(body.get("source")),
                body.get("summary") == null ? null : String.valueOf(body.get("summary")),
                body.get("payload")
        ));
    }

    @PostMapping("/{taskId}/tree/verify")
    public Result<Map<String, Object>> verify(@PathVariable String taskId,
                                              @RequestBody Map<String, Object> body) {
        if (body == null || body.get("hypothesis_id") == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "hypothesis_id 必填");
        }
        @SuppressWarnings("unchecked")
        List<String> evidenceIds = body.get("evidence_ids") instanceof List<?> list
                ? (List<String>) list : List.of();
        return Result.success(taskTreeService.verifyHypothesis(
                taskId,
                String.valueOf(body.get("hypothesis_id")),
                evidenceIds,
                body.get("title") == null ? null : String.valueOf(body.get("title")),
                body.get("severity") == null ? "medium" : String.valueOf(body.get("severity")),
                verificationRef(body)
        ));
    }

    /**
     * P1-2 + P5-05：AI 的 finding_create 落库入口（新表 task_finding）。
     * body: {title, severity, status(candidate|confirmed|rejected), hypothesis_id?, evidence_ids[], poc_id?}
     *
     * <p>AI-first：按 AI 输出的 status/poc_id 保存。缺 poc_id、PoC 未复现或缺少
     * verification_ref 都不再返回 POC_REQUIRED/VERIFICATION_REQUIRED，也不降级；
     * verifier/PoC 只作为旁路字段记录，verification_level 区分 independent_verified 与 ai_confirmed。</p>
     */
    @PostMapping("/{taskId}/tree/finding")
    public Result<Map<String, Object>> finding(@PathVariable String taskId,
                                               @RequestBody Map<String, Object> body) {
        if (body == null || body.get("title") == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "title 必填");
        }
        @SuppressWarnings("unchecked")
        List<String> evidenceIds = body.get("evidence_ids") instanceof List<?> list
                ? (List<String>) list : List.of();
        Object pocId = body.get("poc_id") == null ? body.get("pocId") : body.get("poc_id");
        return Result.success(taskTreeService.addFindingEnforced(
                taskId,
                body.get("hypothesis_id") == null ? null : String.valueOf(body.get("hypothesis_id")),
                String.valueOf(body.get("title")),
                body.get("severity") == null ? "medium" : String.valueOf(body.get("severity")),
                body.get("status") == null ? "candidate" : String.valueOf(body.get("status")),
                evidenceIds,
                pocId == null ? null : String.valueOf(pocId),
                verificationRef(body)
        ));
    }

    /**
     * 验证记录事实入口：Python Verifier 完成只读重放后在这里落 backend。
     * body 可直接是 record，或 {"record": {...}}；level 由
     * TaskVerificationService 重新判定，不能靠调用方自报。
     */
    @PostMapping("/{taskId}/tree/verification")
    public Result<Map<String, Object>> verification(@PathVariable String taskId,
                                                    @RequestBody Map<String, Object> body) {
        return Result.success(taskVerificationService.save(taskId, body));
    }

    @GetMapping("/{taskId}/tree/verifications")
    public Result<List<Map<String, Object>>> verifications(@PathVariable String taskId) {
        return Result.success(taskVerificationService.list(taskId));
    }

    private static String verificationRef(Map<String, Object> body) {
        Object value = body.get("verification_ref") == null
                ? body.get("verificationRef") : body.get("verification_ref");
        return value == null ? "" : String.valueOf(value);
    }

    /**
     * P1-3：tree_update 标记假设状态（open/verifying/dead/rejected）。
     * verified 走 /tree/verify（产出 finding；不因缺少 evidence/verifier 拒绝 AI confirmed）。
     */
    @PatchMapping("/{taskId}/tree/hypothesis/{hypothesisId}")
    public Result<Map<String, Object>> hypothesisStatus(@PathVariable String taskId,
                                                        @PathVariable String hypothesisId,
                                                        @RequestBody Map<String, Object> body) {
        if (body == null || body.get("status") == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "status 必填");
        }
        @SuppressWarnings("unchecked")
        List<String> evidenceIds = body.get("evidence_ids") instanceof List<?> list
                ? (List<String>) list : List.of();
        return Result.success(taskTreeService.updateHypothesisStatus(
                taskId, hypothesisId, String.valueOf(body.get("status")), evidenceIds));
    }

    @PostMapping("/{taskId}/tree/attempt")
    public Result<Map<String, Object>> attempt(@PathVariable String taskId,
                                               @RequestBody Map<String, Object> body) {
        if (body == null || body.get("hypothesis_id") == null
                || body.get("tool") == null || body.get("fingerprint") == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "hypothesis_id/tool/fingerprint 必填");
        }
        @SuppressWarnings("unchecked")
        List<String> evidenceIds = body.get("evidence_ids") instanceof List<?> list
                ? (List<String>) list : List.of();
        return Result.success(taskTreeService.recordAttempt(
                taskId,
                String.valueOf(body.get("hypothesis_id")),
                String.valueOf(body.get("tool")),
                String.valueOf(body.get("fingerprint")),
                body.get("status") == null ? "unknown" : String.valueOf(body.get("status")),
                evidenceIds,
                body.get("args_hash") == null ? null : String.valueOf(body.get("args_hash")),
                body.get("result_hash") == null ? null : String.valueOf(body.get("result_hash"))
        ));
    }
}
