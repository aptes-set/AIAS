package com.sentinel.sentinel_x.utils;

import org.junit.jupiter.api.Test;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 脱敏器测试（P1 审计 A2-5）。
 *
 * 目的：审批 payload / 证据摘要落库前不该出现明文凭据；
 * 不依赖调用方自觉，服务端统一处理。
 */
class SecretRedactorTest {

    @Test
    void sensitiveKeysAreMasked() {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("url", "https://app.test/api");
        payload.put("password", "P@ssw0rd!");
        payload.put("apiKey", "AKIA-abcdef");
        payload.put("Authorization", "Bearer eyJhbGciOi");
        payload.put("cookie", "sid=abc");

        Map<?, ?> out = (Map<?, ?>) SecretRedactor.redact(payload);

        assertThat(out.get("url")).isEqualTo("https://app.test/api");
        assertThat(out.get("password")).isEqualTo(SecretRedactor.MASK);
        assertThat(out.get("apiKey")).isEqualTo(SecretRedactor.MASK);
        assertThat(out.get("Authorization")).isEqualTo(SecretRedactor.MASK);
        assertThat(out.get("cookie")).isEqualTo(SecretRedactor.MASK);
    }

    @Test
    void nestedStructuresAreRedacted() {
        Map<String, Object> inner = new LinkedHashMap<>();
        inner.put("token", "abc123");
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("headers", inner);
        payload.put("list", List.of(Map.of("secret", "s"), Map.of("name", "n")));

        Map<?, ?> out = (Map<?, ?>) SecretRedactor.redact(payload);
        Map<?, ?> headers = (Map<?, ?>) out.get("headers");
        assertThat(headers.get("token")).isEqualTo(SecretRedactor.MASK);

        @SuppressWarnings("unchecked")
        List<Map<String, Object>> list = (List<Map<String, Object>>) out.get("list");
        assertThat(list.get(0).get("secret")).isEqualTo(SecretRedactor.MASK);
        assertThat(list.get(1).get("name")).isEqualTo("n");
    }

    @Test
    void bearerAndJwtValuesAreTruncatedEvenUnderNeutralKeys() {
        assertThat(SecretRedactor.redactString("Bearer eyJ0eXAiOiJKV1QiLCJhbGciOi"))
                .startsWith("Bearer").endsWith(SecretRedactor.MASK);
        // 真实 JWT 形态：三段 base64url，前两段足够长
        assertThat(SecretRedactor.redactString("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc"))
                .endsWith(SecretRedactor.MASK);
        // 短点号串不误伤（避免把 "v1.2.3" 之类当令牌）
        assertThat(SecretRedactor.redactString("v1.2.3")).isEqualTo("v1.2.3");
        assertThat(SecretRedactor.redactString("just a normal note")).isEqualTo("just a normal note");
    }

    @Test
    void nullAndScalarsPassThrough() {
        assertThat(SecretRedactor.redact(null)).isNull();
        assertThat(SecretRedactor.redact(42)).isEqualTo(42);
        assertThat(SecretRedactor.redact(true)).isEqualTo(true);
    }

    @Test
    void inputIsNotMutated() {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("password", "plain");
        SecretRedactor.redact(payload);
        assertThat(payload.get("password")).isEqualTo("plain");
    }

    @Test
    void keyDetectionIsCaseInsensitive() {
        assertThat(SecretRedactor.isSensitiveKey("PASSWORD")).isTrue();
        assertThat(SecretRedactor.isSensitiveKey("X-Api-Key")).isTrue();
        assertThat(SecretRedactor.isSensitiveKey("username")).isFalse();
    }
}
