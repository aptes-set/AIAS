package com.sentinel.sentinel_x.config;

import org.springframework.amqp.core.Binding;
import org.springframework.amqp.core.BindingBuilder;
import org.springframework.amqp.core.DirectExchange;
import org.springframework.amqp.core.Queue;
import org.springframework.amqp.core.QueueBuilder;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.boot.autoconfigure.amqp.RabbitTemplateCustomizer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * 扫描结果死信队列（DLQ）。
 *
 * 消费失败且消息已重投过一次时，consumer 把原始消息显式转发到
 * ``sentinel.dlx`` → ``scan_result_dlq``，然后 ack，避免 poison message
 * 无限循环，同时保留现场供人工重放/排查。
 *
 * 这里不复用 ``scan_result_queue`` 的 x-dead-letter 参数：运行中的队列已经
 * 由 engine 声明，改参数会触发 PRECONDITION_FAILED；显式转发更安全。
 */
@Configuration
public class RabbitDlqConfig {

    public static final String DLX_EXCHANGE = "sentinel.dlx";
    public static final String DLQ_QUEUE = "scan_result_dlq";
    public static final String DLQ_ROUTING_KEY = "scan.result.dead";

    @Bean
    public DirectExchange sentinelDlx() {
        return new DirectExchange(DLX_EXCHANGE, true, false);
    }

    @Bean
    public Queue scanResultDlq() {
        return QueueBuilder.durable(DLQ_QUEUE).build();
    }

    @Bean
    public Binding scanResultDlqBinding(Queue scanResultDlq, DirectExchange sentinelDlx) {
        return BindingBuilder.bind(scanResultDlq).to(sentinelDlx).with(DLQ_ROUTING_KEY);
    }

    /** 生产端 mandatory + confirm/return 日志，避免“发出去了但没人收”. */
    @Bean
    public RabbitTemplateCustomizer sentinelRabbitTemplateCustomizer() {
        return template -> {
            template.setMandatory(true);
            template.setConfirmCallback((correlation, ack, cause) -> {
                if (!ack) {
                    org.slf4j.LoggerFactory.getLogger(RabbitTemplate.class)
                            .error("MQ publish NACK correlation={} cause={}", correlation, cause);
                }
            });
            template.setReturnsCallback(returned -> org.slf4j.LoggerFactory.getLogger(RabbitTemplate.class)
                    .error("MQ message returned: exchange={} routingKey={} reply={}",
                            returned.getExchange(), returned.getRoutingKey(), returned.getReplyText()));
        };
    }
}
