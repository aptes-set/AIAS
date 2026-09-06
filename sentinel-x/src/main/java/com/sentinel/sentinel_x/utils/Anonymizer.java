package com.sentinel.sentinel_x.utils;

import org.springframework.stereotype.Component;

import java.util.regex.Pattern;

/**
 * 案例脱敏工具（模块五）：知识贡献提交前强制执行的本地脱敏。
 *
 * - 真实 URL 域名 → example-target.com（保留协议与路径结构）
 * - 手机号 / 邮箱 / 身份证 / 银行卡 → 掩码占位
 * - IP 地址（含内网地址）→ 1.2.3.4
 * - 用户名上下文（username=xxx / 账号：xxx）→ USER
 * - 保留漏洞类型、参数名、攻击模式、响应差异模式
 *
 * 脱敏幂等：对已脱敏文本再次脱敏不产生二次变化（与 AI 中台 data_anonymizer 对齐）。
 */
@Component
public class Anonymizer {

    private static final Pattern URL_RE = Pattern.compile(
            "(https?://)((?:[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?\\.)+[a-zA-Z]{2,}(?::\\d{1,5})?)");
    private static final Pattern EMAIL_RE = Pattern.compile("[\\w.+-]+@[\\w-]+(?:\\.[\\w-]+)+");
    private static final Pattern IDCARD_RE = Pattern.compile("(?<!\\d)\\d{17}[\\dXx](?!\\d)");
    private static final Pattern PHONE_RE = Pattern.compile("(?<!\\d)1[3-9]\\d{9}(?!\\d)");
    private static final Pattern LANDLINE_RE = Pattern.compile("(?<!\\d)0\\d{2,3}-?\\d{7,8}(?!\\d)");
    private static final Pattern IP_RE = Pattern.compile("(?<!\\d)(?:\\d{1,3}\\.){3}\\d{1,3}(?!\\d)");
    private static final Pattern BANKCARD_RE = Pattern.compile("(?<!\\d)\\d{16,19}(?!\\d)");
    private static final Pattern USERNAME_RE = Pattern.compile(
            "(?i)(username|user_name|login_name|account|账号|用户名|登录名)(\\s*[=:：]\\s*)['\"]?([\\w.\\-@]{2,64})['\"]?");
    private static final Pattern BARE_HOST_RE = Pattern.compile(
            "(?<![\\w./@-])((?:[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?\\.)+"
                    + "(?:com|cn|net|org|io|cc|top|xyz|dev|app|vip|shop|site|online|tech|club|store)\\b)");

    /** 对任意文本执行全量脱敏（幂等）。 */
    public String anonymize(String text) {
        if (text == null || text.isEmpty()) {
            return text;
        }
        String out = URL_RE.matcher(text).replaceAll("$1example-target.com");
        out = EMAIL_RE.matcher(out).replaceAll("<EMAIL>");
        out = IDCARD_RE.matcher(out).replaceAll("<IDCARD>");
        out = PHONE_RE.matcher(out).replaceAll("<PHONE>");
        out = LANDLINE_RE.matcher(out).replaceAll("<PHONE>");
        out = IP_RE.matcher(out).replaceAll("1.2.3.4");
        out = BARE_HOST_RE.matcher(out).replaceAll("example-target.com");
        out = USERNAME_RE.matcher(out).replaceAll("$1$2USER");
        out = BANKCARD_RE.matcher(out).replaceAll("<BANKCARD>");
        return out;
    }

    /** 仅脱敏单个 URL（host 替换，路径/查询结构保留）。 */
    public String anonymizeUrl(String url) {
        return anonymize(url);
    }
}
