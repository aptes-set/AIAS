package com.sentinel.sentinel_x.mq;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.service.LoadAwareDispatcher;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.core.MessageDeliveryMode;
import org.springframework.amqp.core.MessageProperties;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.stereotype.Component;

import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;

@Component
@RequiredArgsConstructor
@Slf4j
public class ScanTaskProducer {

    private final RabbitTemplate rabbitTemplate;
    private final ObjectMapper objectMapper;
    private final LoadAwareDispatcher loadAwareDispatcher;

    /**
     * 发送扫描任务消息到任务队列，确保消息体为 UTF-8 JSON。
     * 发送前执行负载感知调度：等待引擎空闲槽位，并向引擎下发限速控制指令。
     */
    public void sendTask(ScanTask task, Map<String, Object> options) {
        try {
            // 负载感知闭环：等槽位 + 下发限速指令（失败不阻断任务下发）
            loadAwareDispatcher.awaitDispatchSlot();
            loadAwareDispatcher.publishEngineControl();

            // 构造消息体
            Map<String, Object> messageBody = new HashMap<>();
            messageBody.put("taskId", task.getId());
            messageBody.put("target", task.getTarget());
            messageBody.put("scanType", task.getScanType());
            messageBody.put("options", options != null ? options : new HashMap<>());

            // 手动序列化为 JSON 字符串
            String jsonString = objectMapper.writeValueAsString(messageBody);

            // 设置消息属性：持久化、JSON 内容类型、UTF-8 编码
            MessageProperties properties = new MessageProperties();
            properties.setDeliveryMode(MessageDeliveryMode.PERSISTENT);
            properties.setContentType(MessageProperties.CONTENT_TYPE_JSON);
            properties.setContentEncoding("UTF-8");

            // 创建消息对象
            Message message = new Message(jsonString.getBytes(java.nio.charset.StandardCharsets.UTF_8), properties);

            // 发送到任务队列（队列名必须与 Python 引擎配置一致）
            rabbitTemplate.send("scan_task_queue", message);

            log.debug("已发送任务消息到 scan_task_queue, taskId={}", task.getId());
        } catch (Exception e) {
            log.error("发送任务消息失败", e);
            throw new RuntimeException("发送任务消息失败", e);
        }
    }
    /**
     * 发送停止任务指令到任务队列
     */
    public void sendStopTask(Long taskId) {
        try {
            Map<String, Object> messageBody = new HashMap<>();
            messageBody.put("type", "stop");
            messageBody.put("taskId", taskId);

            String jsonString = objectMapper.writeValueAsString(messageBody);
            MessageProperties properties = new MessageProperties();
            properties.setDeliveryMode(MessageDeliveryMode.PERSISTENT);
            properties.setContentType(MessageProperties.CONTENT_TYPE_JSON);
            properties.setContentEncoding("UTF-8");
            Message message = new Message(jsonString.getBytes(StandardCharsets.UTF_8), properties);
            rabbitTemplate.send("scan_task_queue", message);
            log.debug("已发送停止指令到 scan_task_queue, taskId={}", taskId);
        } catch (Exception e) {
            log.error("发送停止指令失败", e);
            throw new RuntimeException("发送停止指令失败", e);
        }
    }
}