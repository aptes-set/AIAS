package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import lombok.Data;

/** 公共任务对话框发送消息请求体；sender/kind 由服务端固定为 user/message。 */
@Data
public class TaskMessagePostRequest {
    @NotBlank(message = "content 必填")
    private String content;
}
