package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * P7-1 登录态（auth_session）。
 *
 * <p>cookies / headers 只以 AES-256-GCM 密文落库（{@code cookiesEnc} / {@code headersEnc}），
 * 类里**没有**任何明文字段，避免"顺手加个明文列"把契约 I2 打破。</p>
 */
@Data
@TableName("auth_session")
public class AuthSession {

    @TableId(value = "id", type = IdType.INPUT)
    private String id;

    private String taskId;

    private Long userId;

    private String label;

    private String roleTag;

    /** base64(iv[12] || ciphertext || tag[16])，明文是 cookies 的 JSON。 */
    private String cookiesEnc;

    /** 同上，明文是 headers 的 JSON。 */
    private String headersEnc;

    private LocalDateTime createdAt;

    private LocalDateTime expiresAt;

    private LocalDateTime revokedAt;

    private String sourceEvidenceId;
}
