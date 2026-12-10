package com.sentinel.sentinel_x.mq;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.rabbitmq.client.Channel;
import com.sentinel.sentinel_x.common.TaskStatus;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.mapper.ScanTaskMapper;
import com.sentinel.sentinel_x.service.AssetService;
import com.sentinel.sentinel_x.service.CrawlResultImportService;
import com.sentinel.sentinel_x.service.ScanReportService;
import com.sentinel.sentinel_x.service.ScanTaskService;
import com.sentinel.sentinel_x.service.ScanVulnImportService;
import com.sentinel.sentinel_x.service.VulnerabilityService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * B2：停止的扫描任务收到引擎迟到终态回执时，补结果 + 出未完成报告 + 状态保持 STOPPED。
 *
 * <p>验收 A2-1 的两条：①停止后补结果；②连投两次只入库一次（幂等键 = scan_report 已存在）。</p>
 */
class ScanTaskConsumerTest {

    private static final long TASK_ID = 42L;
    private static final long USER_ID = 1L;

    private ScanTaskService scanTaskService;
    private ScanTaskMapper scanTaskMapper;
    private ScanReportService scanReportService;
    private VulnerabilityService vulnerabilityService;
    private ScanTaskConsumer consumer;

    @BeforeEach
    void setUp() {
        scanTaskService = mock(ScanTaskService.class);
        scanTaskMapper = mock(ScanTaskMapper.class);
        scanReportService = mock(ScanReportService.class);
        vulnerabilityService = mock(VulnerabilityService.class);
        consumer = new ScanTaskConsumer(
                scanTaskService,
                new ObjectMapper(),
                scanTaskMapper,
                scanReportService,
                vulnerabilityService,
                mock(ScanVulnImportService.class),
                mock(AssetService.class),
                mock(CrawlResultImportService.class),
                mock(RabbitTemplate.class));
    }

    private ScanTask stoppedTask() {
        ScanTask task = new ScanTask();
        task.setId(TASK_ID);
        task.setUserId(USER_ID);
        task.setScanType("ssrf");
        task.setStatus(TaskStatus.STOPPED.getCode());
        task.setAutoReport(true);
        task.setErrorMsg("用户手动停止");
        return task;
    }

    private void deliver(String status, Object result) {
        Map<String, Object> message = new LinkedHashMap<>();
        message.put("status", status);
        message.put("result", result);
        ReflectionTestUtils.invokeMethod(consumer, "handleResult", TASK_ID, message);
    }

    @Test
    void stoppedTaskKeepsLateResultAndGeneratesIncompleteReport() throws Exception {
        when(scanTaskMapper.selectById(TASK_ID)).thenReturn(stoppedTask());
        when(scanReportService.hasReport(TASK_ID)).thenReturn(false);
        when(vulnerabilityService.importFromScanResult(anyLong(), anyLong(), anyString())).thenReturn(1);
        CountDownLatch reportLatch = new CountDownLatch(1);
        when(scanReportService.generateReport(TASK_ID, USER_ID)).thenAnswer(invocation -> {
            reportLatch.countDown();
            return 99L;
        });

        deliver("SUCCESS", Map.of("vulns", List.of(Map.of("title", "SSRF"))));

        // 结果被保留（不再被清空），状态仍是 STOPPED
        verify(scanTaskService).updateTaskStatusAndResult(
                eq(TASK_ID), eq(TaskStatus.STOPPED.getCode()), eq("用户手动停止"), anyString());
        // 状态绝不能被迟到的终态改成 FINISHED
        verify(scanTaskService, never()).updateTaskStatusAndResult(
                eq(TASK_ID), eq(TaskStatus.FINISHED.getCode()), any(), any());
        assertTrue(reportLatch.await(5, TimeUnit.SECONDS), "停止任务必须自动生成（未完成）报告");
        verify(scanReportService).generateReport(TASK_ID, USER_ID);
    }

    @Test
    void doubleDeliveryImportsOnlyOnce() throws Exception {
        when(scanTaskMapper.selectById(TASK_ID)).thenReturn(stoppedTask());
        // 第一次：还没有报告 → 入库 + 出报告；第二次：报告已存在 → 只补结果
        when(scanReportService.hasReport(TASK_ID)).thenReturn(false, true);
        when(vulnerabilityService.importFromScanResult(anyLong(), anyLong(), anyString())).thenReturn(1);
        CountDownLatch reportLatch = new CountDownLatch(1);
        when(scanReportService.generateReport(TASK_ID, USER_ID)).thenAnswer(invocation -> {
            reportLatch.countDown();
            return 99L;
        });

        Map<String, Object> result = Map.of("vulns", List.of(Map.of("title", "SSRF")));
        deliver("SUCCESS", result);
        assertTrue(reportLatch.await(5, TimeUnit.SECONDS), "第一次投递应生成报告");
        deliver("PARTIAL", result);

        verify(vulnerabilityService, times(1)).importFromScanResult(eq(TASK_ID), eq(USER_ID), anyString());
        verify(scanReportService, times(1)).generateReport(TASK_ID, USER_ID);
        // 两次都只补结果、不改状态
        verify(scanTaskService, times(2)).updateTaskStatusAndResult(
                eq(TASK_ID), eq(TaskStatus.STOPPED.getCode()), eq("用户手动停止"), anyString());
    }
}
