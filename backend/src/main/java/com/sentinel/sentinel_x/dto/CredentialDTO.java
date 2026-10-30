package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.Data;

import java.util.Map;

/**
 * 新建凭据入参（P1 Step 4）。
 *
 * <p>{@code fields} 是明文凭据字段，例如 basic: {username, password}；
 * bearer: {token}；cookie: {name, value}。落库前加密，接口永不回显。</p>
 */
@Data
public class CredentialDTO {

    @NotBlank(message = "label 不能为空")
    @Size(max = 128, message = "label 过长")
    private String label;

    /** basic | bearer | cookie | ssh | aws_key | api_key */
    @NotBlank(message = "kind 不能为空")
    private String kind;

    private Long engagementId;

    @NotNull(message = "fields 不能为空")
    private Map<String, Object> fields;

    /** 有效期（天）；不传默认 30 天；<=0 表示不过期 */
    private Integer expiresInDays;
}
