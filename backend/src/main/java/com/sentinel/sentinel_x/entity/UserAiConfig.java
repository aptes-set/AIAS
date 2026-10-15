package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("user_ai_config")
public class UserAiConfig {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long userId;
    private String provider;
    /** AES-256-GCM 密文（base64），仅内部 Service 层解密 */
    private String apiKeyEnc;
    private String baseUrl;
    private String model;
    private Integer enabled;
    /** 用户默认 provider（同一用户仅一条为 1） */
    private Integer isDefault;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
