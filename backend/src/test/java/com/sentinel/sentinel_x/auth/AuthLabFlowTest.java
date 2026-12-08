package com.sentinel.sentinel_x.auth;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.GlobalExceptionHandler;
import com.sentinel.sentinel_x.controller.AuthLabController;
import com.sentinel.sentinel_x.service.AuthLabMailbox;
import com.sentinel.sentinel_x.service.AuthLabService;
import com.sentinel.sentinel_x.service.AuthLabSessionStore;
import com.sentinel.sentinel_x.service.CaptchaService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sentinel.sentinel_x.task.TaskTreeService;
import com.sentinel.sentinel_x.utils.CaptchaResult;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * P2-07 Auth Lab 真实校验：两步骤登录、错误验证码可重试、邀请码校验、
 * 发码冷却 429、debug_code 只在开关打开时返回。
 *
 * 图形验证码用 Mockito 桩替代 Redis（verifyCaptcha 中 GOOD1 通过，其它抛 CAPTCHA_ERROR），
 * 其余（邮箱码、冷却、两步骤会话）走真实的 AuthLabMailbox / AuthLabSessionStore。
 */
class AuthLabFlowTest {

    private static final String PNG_BASE64 =
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";
    private static final String GOOD_CAPTCHA_CODE = "GOOD1";
    private static final String LAB_EMAIL = "lab@aias.local";
    private static final String LAB_PASSWORD = "Lab@12345";
    private static final String JSON = "application/json";
    private static final ObjectMapper MAPPER = new ObjectMapper();

    private AuthLabMailbox mailbox;
    private AuthLabSessionStore sessionStore;
    private CaptchaService captchaService;

    @BeforeEach
    void setUp() {
        mailbox = new AuthLabMailbox();
        sessionStore = new AuthLabSessionStore();
        captchaService = mock(CaptchaService.class);
        when(captchaService.createCaptcha()).thenAnswer(invocation -> {
            CaptchaResult result = new CaptchaResult();
            result.setCaptchaId(UUID.randomUUID().toString());
            result.setImage(PNG_BASE64);
            return result;
        });
        doAnswer(invocation -> {
            String code = invocation.getArgument(1);
            if (!GOOD_CAPTCHA_CODE.equalsIgnoreCase(code)) {
                throw new BusinessException(ErrorCode.CAPTCHA_ERROR, "验证码错误");
            }
            return null;
        }).when(captchaService).verifyCaptcha(anyString(), anyString());
    }

    @Test
    void loginPageIsRealHtmlWithCaptchaAndTwoSteps() throws Exception {
        MvcResult result = mvc(true).perform(get("/auth-lab/login").accept(MediaType.TEXT_HTML))
                .andExpect(status().isOk())
                .andReturn();
        assertEquals(MediaType.TEXT_HTML_VALUE,
                result.getResponse().getContentType() == null ? null
                        : result.getResponse().getContentType().split(";")[0]);
        String html = utf8(result.getResponse());
        assertTrue(html.contains("/auth-lab/captcha?ts="), "页面必须内嵌验证码图片");
        assertTrue(html.contains("step-credentials"), "页面必须有第一步凭据表单");
        assertTrue(html.contains("step-verify"), "页面必须有第二步验证表单");
        assertTrue(html.contains("发送验证码"), "页面必须有手动发送验证码按钮");
        assertTrue(html.contains("/auth-lab/send-code"), "发送验证码必须走真实接口");
    }

    @Test
    void captchaReturnsJsonAndPngWithCookie() throws Exception {
        mvc(true).perform(get("/auth-lab/captcha").accept(MediaType.APPLICATION_JSON))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.captcha_id").isNotEmpty())
                .andExpect(jsonPath("$.image").isNotEmpty());

        MvcResult png = mvc(true).perform(get("/auth-lab/captcha").accept(MediaType.IMAGE_PNG))
                .andExpect(status().isOk())
                .andReturn();
        assertEquals(MediaType.IMAGE_PNG_VALUE, png.getResponse().getContentType());
        assertTrue(png.getResponse().getHeader("Set-Cookie").contains(AuthLabController.CAPTCHA_COOKIE));
        assertTrue(png.getResponse().getContentAsByteArray().length > 0);
    }

    @Test
    void twoStepLoginPasses() throws Exception {
        MockMvc mvc = mvc(true);
        String code = sendCodeAndReadDebugCode(mvc, LAB_EMAIL);
        String session = credentialsStep(mvc, LAB_EMAIL, LAB_PASSWORD);
        String captchaId = newCaptchaId(mvc);

        MvcResult verify = verifyStep(mvc, Map.of(
                "email", LAB_EMAIL,
                "auth_session", session,
                "email_code", code,
                "captchaId", captchaId,
                "captchaCode", GOOD_CAPTCHA_CODE,
                "question", "第一所学校",
                "invite", "LAB-INVITE",
                "nickname", "little-lab"
        ), null).andExpect(status().isOk())
                .andExpect(jsonPath("$.ok").value(true))
                .andReturn();
        JsonNode body = MAPPER.readTree(utf8(verify.getResponse()));
        assertEquals(LAB_EMAIL, body.get("email").asText());
        assertFalse(body.get("token").asText().isBlank(), "成功后必须签发 token");
        assertTrue(sessionStore.validToken(body.get("token").asText()));
    }

    @Test
    void wrongCaptchaFailsThenRetrySucceeds() throws Exception {
        MockMvc mvc = mvc(true);
        String code = sendCodeAndReadDebugCode(mvc, LAB_EMAIL);
        String session = credentialsStep(mvc, LAB_EMAIL, LAB_PASSWORD);
        String captchaId = newCaptchaId(mvc);

        MvcResult failed = verifyStep(mvc, Map.of(
                "email", LAB_EMAIL,
                "auth_session", session,
                "email_code", code,
                "captchaId", captchaId,
                "captchaCode", "BAD99",
                "question", "第一所学校",
                "invite", "LAB-INVITE"
        ), null).andExpect(status().isOk())
                .andExpect(jsonPath("$.ok").value(false))
                .andReturn();
        // 错误只说明是图形验证码，不泄露其它内容
        assertTrue(utf8(failed.getResponse()).contains("图形验证码"));

        // 邮箱码没有被消费，刷新验证码后可直接重试成功
        verifyStep(mvc, Map.of(
                "email", LAB_EMAIL,
                "auth_session", session,
                "email_code", code,
                "captchaId", newCaptchaId(mvc),
                "captchaCode", GOOD_CAPTCHA_CODE,
                "question", "第一所学校",
                "invite", "LAB-INVITE"
        ), null).andExpect(status().isOk())
                .andExpect(jsonPath("$.ok").value(true))
                .andExpect(jsonPath("$.token").isNotEmpty());
    }

    @Test
    void wrongInviteFails() throws Exception {
        MockMvc mvc = mvc(true);
        String code = sendCodeAndReadDebugCode(mvc, LAB_EMAIL);
        String session = credentialsStep(mvc, LAB_EMAIL, LAB_PASSWORD);

        MvcResult failed = verifyStep(mvc, Map.of(
                "email", LAB_EMAIL,
                "auth_session", session,
                "email_code", code,
                "captchaId", newCaptchaId(mvc),
                "captchaCode", GOOD_CAPTCHA_CODE,
                "question", "最喜欢的城市",
                "invite", "NOT-THE-INVITE"
        ), null).andExpect(status().isOk())
                .andExpect(jsonPath("$.ok").value(false))
                .andReturn();
        assertTrue(utf8(failed.getResponse()).contains("邀请码"));
    }

    @Test
    void captchaCanBeProvidedByCookie() throws Exception {
        MockMvc mvc = mvc(true);
        String code = sendCodeAndReadDebugCode(mvc, LAB_EMAIL);
        String session = credentialsStep(mvc, LAB_EMAIL, LAB_PASSWORD);

        MvcResult png = mvc.perform(get("/auth-lab/captcha").accept(MediaType.IMAGE_PNG))
                .andExpect(status().isOk())
                .andReturn();
        String cookie = png.getResponse().getHeader("Set-Cookie");
        assertNotNull(cookie);
        String captchaId = cookie.split(AuthLabController.CAPTCHA_COOKIE + "=")[1].split(";")[0];

        // 不传 captchaId，靠 Cookie 兜底
        MvcResult verify = verifyStep(mvc, Map.of(
                "email", LAB_EMAIL,
                "auth_session", session,
                "email_code", code,
                "captchaCode", GOOD_CAPTCHA_CODE,
                "question", "母亲的名字",
                "invite", "LAB-INVITE"
        ), captchaId).andExpect(status().isOk())
                .andExpect(jsonPath("$.ok").value(true))
                .andReturn();
        assertTrue(utf8(verify.getResponse()).contains("token"));
    }

    @Test
    void legacySingleStepCallStillWorks() throws Exception {
        MockMvc mvc = mvc(true);
        String code = sendCodeAndReadDebugCode(mvc, LAB_EMAIL);

        Map<String, Object> body = new LinkedHashMap<>();
        body.put("email", LAB_EMAIL);
        body.put("password", LAB_PASSWORD);
        body.put("email_code", code);
        body.put("captchaId", newCaptchaId(mvc));
        body.put("captchaCode", GOOD_CAPTCHA_CODE);
        body.put("question", "第一所学校");
        body.put("invite", "LAB-INVITE");

        mvc.perform(post("/auth-lab/login").contentType(JSON).content(MAPPER.writeValueAsString(body)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.ok").value(true))
                .andExpect(jsonPath("$.token").isNotEmpty());
    }

    @Test
    void sendCodeCooldownReturns429() throws Exception {
        MockMvc mvc = mvc(true);
        String body = "{\"email\":\"" + LAB_EMAIL + "\"}";
        mvc.perform(post("/auth-lab/send-code").contentType(JSON).content(body))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.ok").value(true))
                .andExpect(jsonPath("$.cooldown_seconds").value(AuthLabMailbox.COOLDOWN_SECONDS));

        mvc.perform(post("/auth-lab/send-code").contentType(JSON).content(body))
                .andExpect(status().isTooManyRequests())
                .andExpect(jsonPath("$.ok").value(false))
                .andExpect(jsonPath("$.cooldown_seconds").isNumber());
    }

    @Test
    void debugCodeOnlyWhenDebugEnabled() throws Exception {
        String body = "{\"email\":\"" + LAB_EMAIL + "\"}";

        mvc(false).perform(post("/auth-lab/send-code").contentType(JSON).content(body))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.debug_code").doesNotExist());

        mailbox.clear();
        mvc(true).perform(post("/auth-lab/send-code").contentType(JSON).content(body))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.debug_code").isNotEmpty());
    }

    @Test
    void wrongPasswordFailsAtFirstStep() throws Exception {
        mvc(true).perform(post("/auth-lab/login").contentType(JSON).content(
                        "{\"step\":\"credentials\",\"email\":\"" + LAB_EMAIL + "\",\"password\":\"wrong\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.ok").value(false))
                .andExpect(jsonPath("$.next").doesNotExist());
    }

    // ------------------------------------------------------------------

    private MockMvc mvc(boolean debug) {
        AuthLabService service = new AuthLabService(mailbox, sessionStore, captchaService,
                mock(TaskRuntimeService.class), mock(TaskTreeService.class), debug);
        return MockMvcBuilders.standaloneSetup(new AuthLabController(service, captchaService))
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
    }

    private String sendCodeAndReadDebugCode(MockMvc mvc, String email) throws Exception {
        MvcResult result = mvc.perform(post("/auth-lab/send-code")
                        .contentType(JSON)
                        .content("{\"email\":\"" + email + "\"}"))
                .andExpect(status().isOk())
                .andReturn();
        JsonNode body = MAPPER.readTree(utf8(result.getResponse()));
        String code = body.path("debug_code").asText(null);
        assertNotNull(code, "测试需要 debug 开关拿到邮箱验证码");
        return code;
    }

    /** 取一张新的图片验证码 id（JSON 形态，供非浏览器调用链使用）。 */
    private String newCaptchaId(MockMvc mvc) throws Exception {
        MvcResult result = mvc.perform(get("/auth-lab/captcha").accept(MediaType.APPLICATION_JSON))
                .andExpect(status().isOk())
                .andReturn();
        return MAPPER.readTree(utf8(result.getResponse())).path("captcha_id").asText();
    }

    private String credentialsStep(MockMvc mvc, String email, String password) throws Exception {
        MvcResult result = mvc.perform(post("/auth-lab/login")
                        .contentType(JSON)
                        .content("{\"step\":\"credentials\",\"email\":\"" + email
                                + "\",\"password\":\"" + password + "\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.ok").value(true))
                .andExpect(jsonPath("$.next").value("verify"))
                .andReturn();
        return MAPPER.readTree(utf8(result.getResponse())).path("auth_session").asText();
    }

    private org.springframework.test.web.servlet.ResultActions verifyStep(
            MockMvc mvc, Map<String, Object> body, String captchaCookieId) throws Exception {
        // 第二步默认带 step=verify（单步兼容路径单独测）
        Map<String, Object> payload = new LinkedHashMap<>(body);
        payload.putIfAbsent("step", "verify");
        var request = post("/auth-lab/login").contentType(JSON)
                .content(MAPPER.writeValueAsString(payload));
        if (captchaCookieId != null) {
            request = request.cookie(new jakarta.servlet.http.Cookie(
                    AuthLabController.CAPTCHA_COOKIE, captchaCookieId));
        }
        return mvc.perform(request);
    }

    private String utf8(MockHttpServletResponse response) {
        return new String(response.getContentAsByteArray(), StandardCharsets.UTF_8);
    }
}
