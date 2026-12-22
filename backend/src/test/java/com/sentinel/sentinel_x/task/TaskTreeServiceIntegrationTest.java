package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskView;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.transaction.annotation.Transactional;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

@SpringBootTest
@Transactional
class TaskTreeServiceIntegrationTest {

    @Autowired
    private TaskRuntimeService taskRuntimeService;

    @Autowired
    private TaskTreeService taskTreeService;

    @Test
    void frontierAndDuplicateAttemptAreDeterministic() {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget("https://tree-smoke.example");
        TaskView task = taskRuntimeService.create(1L, request);

        Map<String, Object> tree = taskTreeService.getOrCreate(task.getTaskId());
        assertTrue(tree.containsKey("hypotheses"));
        assertTrue(((List<?>) tree.get("hypotheses")).isEmpty());
        taskTreeService.addHypothesis(task.getTaskId(), "business", "frontier smoke", "", 0.5);
        List<Map<String, Object>> frontier = taskTreeService.frontier(task.getTaskId(), 5);
        assertEquals(1, frontier.size());
        String hypothesisId = String.valueOf(frontier.get(0).get("id"));

        Map<String, Object> first = taskTreeService.recordAttempt(
                task.getTaskId(), hypothesisId, "http_request", "fp-p4-integration",
                "success", List.of("EV-1"));
        assertFalse((Boolean) first.get("duplicate"));

        Map<String, Object> second = taskTreeService.recordAttempt(
                task.getTaskId(), hypothesisId, "http_request", "fp-p4-integration",
                "success", List.of());
        assertTrue((Boolean) second.get("duplicate"));
        Map<String, Object> treeAfter = taskTreeService.get(task.getTaskId());
        List<Map<String, Object>> attempts = (List<Map<String, Object>>) treeAfter.get("attempts");
        assertEquals(2, attempts.size());
        assertEquals("duplicate", attempts.get(1).get("status"));
    }

    @Test
    void targetModelAndEvidenceGateProduceConfirmedChain() {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget("https://tree-verified.example");
        TaskView task = taskRuntimeService.create(1L, request);
        taskTreeService.addHypothesis(task.getTaskId(), "business", "confirmed chain smoke", "", 0.5);
        Map<String, Object> tree = taskTreeService.get(task.getTaskId());
        Map<String, Object> root = ((List<Map<String, Object>>) tree.get("hypotheses")).get(0);
        String hypothesisId = String.valueOf(root.get("id"));

        taskTreeService.updateTargetModel(task.getTaskId(), Map.of(
                "tech_stack", List.of("nginx"),
                "actors", List.of("anonymous"),
                "workflows", List.of("/login")
        ));
        Map<String, Object> evidence = taskTreeService.addEvidence(
                task.getTaskId(), "http_exchange", "http_request",
                "HTTP 200", Map.of("status", 200));
        String evidenceId = String.valueOf(evidence.get("id"));

        Map<String, Object> finding = taskTreeService.verifyHypothesis(
                task.getTaskId(), hypothesisId, List.of(evidenceId),
                "Auth boundary", "high");
        assertEquals("confirmed", finding.get("status"));

        Map<String, Object> chain = taskTreeService.attackChain(task.getTaskId());
        assertEquals(1, ((List<?>) chain.get("confirmed")).size());
        Map<String, Object> model = (Map<String, Object>) taskTreeService.get(task.getTaskId()).get("target");
        assertTrue(((List<?>) model.get("tech_stack")).contains("nginx"));
    }

    @Test
    void threeSuccessesWithoutEvidenceAlsoMarkDead() {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget("https://tree-no-evidence.example");
        TaskView task = taskRuntimeService.create(1L, request);
        taskTreeService.addHypothesis(task.getTaskId(), "business", "no evidence smoke", "", 0.5);
        List<Map<String, Object>> frontier = taskTreeService.frontier(task.getTaskId(), 5);
        String hypothesisId = String.valueOf(frontier.get(0).get("id"));

        for (int i = 0; i < 3; i++) {
            taskTreeService.recordAttempt(
                    task.getTaskId(), hypothesisId, "http_request",
                    "fp-no-evidence-" + i, "success", List.of());
        }
        Map<String, Object> tree = taskTreeService.get(task.getTaskId());
        Map<String, Object> dead = ((List<Map<String, Object>>) tree.get("hypotheses")).stream()
                .filter(h -> hypothesisId.equals(String.valueOf(h.get("id"))))
                .findFirst().orElseThrow();
        assertEquals("dead", dead.get("status"));
    }

    @Test
    void staleTreeVersionIsRejected() {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget("https://tree-version.example");
        TaskView task = taskRuntimeService.create(1L, request);
        Map<String, Object> tree = taskTreeService.get(task.getTaskId());
        int version = ((Number) tree.get("version")).intValue();
        taskTreeService.saveWithExpectedVersion(task.getTaskId(), tree, version);
        assertThrows(Exception.class,
                () -> taskTreeService.saveWithExpectedVersion(task.getTaskId(), tree, version));
    }

    @Test
    void threeFailuresMarkHypothesisDead() {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget("https://tree-dead.example");
        TaskView task = taskRuntimeService.create(1L, request);
        taskTreeService.addHypothesis(task.getTaskId(), "business", "dead smoke", "", 0.5);
        List<Map<String, Object>> frontier = taskTreeService.frontier(task.getTaskId(), 5);
        String hypothesisId = String.valueOf(frontier.get(0).get("id"));

        for (int i = 0; i < 3; i++) {
            taskTreeService.recordAttempt(
                    task.getTaskId(), hypothesisId, "http_request",
                    "fp-dead-" + i, "failed", List.of());
        }

        Map<String, Object> tree = taskTreeService.get(task.getTaskId());
        List<Map<String, Object>> hyps = (List<Map<String, Object>>) tree.get("hypotheses");
        Map<String, Object> dead = hyps.stream()
                .filter(h -> hypothesisId.equals(String.valueOf(h.get("id"))))
                .findFirst().orElseThrow();
        assertEquals("dead", dead.get("status"));
        assertTrue(hyps.size() >= 2); // pivot hypothesis
    }
}
