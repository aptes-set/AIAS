package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.service.AuthLabService;
import com.sentinel.sentinel_x.service.CaptchaService;
import com.sentinel.sentinel_x.utils.CaptchaResult;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseCookie;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * AUTH-CAPTCHA 靶场（P2-07）：真实两步骤登录，不写数据库、不写任务。
 *
 * - GET  /auth-lab/login      真实 HTML 登录页（浏览器模式 / Playwright 用）
 * - GET  /auth-lab/captcha    JSON {captcha_id, image}；被 &lt;img&gt; 直接引用时返回 PNG，
 *                             并通过 LAB_CAPTCHA_ID Cookie 携带本次验证码 id
 * - POST /auth-lab/send-code  发邮箱验证码，30 秒冷却，冷却期重复返回 429
 * - POST /auth-lab/login      step=credentials | step=verify，兼容旧单步全字段调用
 *
 * 图形验证码复用 CaptchaService（Redis，一次性），密码只在内存比较、不回显。
 */
@RestController
@RequestMapping("/auth-lab")
@RequiredArgsConstructor
public class AuthLabController {

    /** Cookie 名：页面 &lt;img src="/auth-lab/captcha"&gt; 与服务端共享验证码 id。 */
    public static final String CAPTCHA_COOKIE = "LAB_CAPTCHA_ID";

    private final AuthLabService authLabService;
    private final CaptchaService captchaService;

    @GetMapping(value = "/login", produces = MediaType.TEXT_HTML_VALUE)
    public ResponseEntity<String> loginPage() {
        return ResponseEntity.ok()
                .contentType(new MediaType(MediaType.TEXT_HTML, java.nio.charset.StandardCharsets.UTF_8))
                .header(HttpHeaders.CACHE_CONTROL, "no-store")
                .body(authLabService.loginPage());
    }

    /**
     * 图形验证码。Accept 含 image/* 时返回 PNG 并下发 Cookie（浏览器 &lt;img&gt; 场景）；
     * 否则返回 JSON {captcha_id, image}（自动化/Adapter 场景）。
     *
     * <p>2A/T3：**两条分支都下发 Cookie**。多步登录里"图"可能由自动化接口取（JSON），
     * 但最终的 POST /auth-lab/login 若不带 captchaId，服务端按 Cookie 校验 ——
     * JSON 分支不下发 Cookie 会让"看图输入"与"服务端校验的那张图"不是同一张，
     * 表现为"图形验证码错误或已失效"（实测）。</p>
     */
    @GetMapping("/captcha")
    public ResponseEntity<?> captcha(
            @RequestHeader(value = HttpHeaders.ACCEPT, required = false) String accept,
            @RequestParam(value = "ts", required = false) String ts) {
        CaptchaResult result = captchaService.createCaptcha();
        boolean wantsImage = accept != null && accept.toLowerCase().contains("image/");
        if (!wantsImage) {
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("captcha_id", result.getCaptchaId());
            body.put("image", result.getImage());
            return ResponseEntity.ok()
                    .header(HttpHeaders.CACHE_CONTROL, "no-store")
                    .header(HttpHeaders.SET_COOKIE, captchaCookie(result.getCaptchaId()).toString())
                    .body(body);
        }
        byte[] png = Base64.getDecoder().decode(result.getImage());
        return ResponseEntity.ok()
                .contentType(MediaType.IMAGE_PNG)
                .header(HttpHeaders.CACHE_CONTROL, "no-store")
                .header(HttpHeaders.SET_COOKIE, captchaCookie(result.getCaptchaId()).toString())
                .body(png);
    }

    /** 页面 &lt;img&gt; 与自动化接口共用同一个 Cookie 语义（同名/同 path/同 TTL）。 */
    private ResponseCookie captchaCookie(String captchaId) {
        return ResponseCookie.from(CAPTCHA_COOKIE, captchaId)
                .path("/auth-lab")
                .maxAge(300)
                .sameSite("Lax")
                .build();
    }

    /** 发邮箱验证码；冷却期内重复申请返回 429。 */
    @PostMapping("/send-code")
    public ResponseEntity<Map<String, Object>> sendCode(@RequestBody(required = false) Map<String, Object> body) {
        AuthLabService.SendCodeOutcome outcome =
                authLabService.sendCode(body == null ? null : asText(body.get("email")));
        HttpStatus status = outcome.rateLimited() ? HttpStatus.TOO_MANY_REQUESTS : HttpStatus.OK;
        return ResponseEntity.status(status).body(outcome.body());
    }

    /** 两步骤登录入口（无 step 时走单步全字段兼容路径）。 */
    @PostMapping("/login")
    public Map<String, Object> login(@RequestBody(required = false) Map<String, Object> body,
                                     @CookieValue(value = CAPTCHA_COOKIE, required = false) String captchaCookie) {
        return authLabService.login(body, captchaCookie);
    }

    private String asText(Object value) {
        return value == null ? null : String.valueOf(value);
    }
}
