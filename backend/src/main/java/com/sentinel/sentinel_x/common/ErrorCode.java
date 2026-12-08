package com.sentinel.sentinel_x.common;

public class ErrorCode {
    public static final Integer USER_NOT_FOUND = 20001;
    public static final Integer PASSWORD_ERROR = 20002;
    public static final Integer USER_EXIST = 20003;
    public static final Integer CAPTCHA_ERROR = 20004;
    public static final Integer TOKEN_INVALID = 40001;
    public static final Integer NO_PERMISSION = 30001;
    public static final Integer SYSTEM_ERROR = 50000;
    public static final Integer PARAM_ERROR = 40002;
    /** P0-2：路径不存在（已删除/未挂载的旧接口也走这个语义，HTTP 也是 404） */
    public static final Integer API_NOT_FOUND = 40400;
    /** P0-2：路径存在但 HTTP 方法不支持，HTTP 405 */
    public static final Integer METHOD_NOT_ALLOWED = 40500;
    public static final Integer ROLE_NOT_FOUND = 20005;
    public static final Integer PERMISSION_NOT_FOUND = 20006;

    // ---------------- AIAS 8.0 TaskRuntime ----------------
    public static final Integer TASK_NOT_FOUND = 40401;
    public static final Integer TASK_CONFLICT = 40901;
    public static final Integer TASK_INVALID_TRANSITION = 40902;

    // ---------------- AI 商业化（钱包/计费/订单） ----------------
    /** 积分余额不足 */
    /** 订单不存在或状态不允许当前操作 */
    /** AI 模型不存在或已停用 */
    public static final Integer AI_MODEL_NOT_FOUND = 21003;
    /** 支付渠道未配置 / 回调校验失败 */

}
