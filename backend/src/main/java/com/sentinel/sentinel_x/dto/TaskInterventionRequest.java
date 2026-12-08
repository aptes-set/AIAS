package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.Size;
import lombok.Data;

/**
 * P2-09 任务干预请求。
 * action 取值：{@code note | hint | pause | resume}。
 */
@Data
public class TaskInterventionRequest {

    /** note/hint 只记事件，pause/resume 走状态机。 */
    private String action = "note";

    @Size(max = 2000, message = "message 过长")
    private String message = "";
}
