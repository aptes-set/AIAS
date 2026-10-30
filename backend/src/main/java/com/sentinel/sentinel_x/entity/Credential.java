package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 凭据保险箱（P1 Step 4）。
 *
 * <p>硬约束：</p>
 * <ul>
 *   <li>只有 {@code label/kind} 可进入 prompt 与事件；</li>
 *   <li>明文只在工具层解析（{@code /api/internal/credentials/{id}/resolve}），并写审计；</li>
 *   <li>{@code encryptedBlob} 是 AES-GCM 密文（Base64 文本的 UTF-8 字节），永不外露。</li>
 * </ul>
 */
@Data
@TableName("credential")
public class Credential {

    @TableId(type = IdType.AUTO)
    private Long id;

    private Long userId;
    private Long engagementId;

    private String label;

    /** basic | bearer | cookie | ssh | aws_key | api_key */
    private String kind;

    /** AES-GCM 密文（Base64 文本的字节），不参与任何对外 JSON */
    private byte[] encryptedBlob;

    /** sha256(label|kind|secret) 的十六进制，用于去重与审计（不可逆） */
    private String fingerprint;

    private LocalDateTime expiresAt;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
