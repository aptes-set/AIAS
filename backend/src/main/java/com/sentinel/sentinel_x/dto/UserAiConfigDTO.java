package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

@Data
public class UserAiConfigDTO {
    private Long id;

    @NotBlank(message = "provider 不能为空")
    @Size(max = 32)
    private String provider;

    /** 新增时必填；更新时传空表示不改 Key */
    @Size(max = 512)
    private String apiKey;

    @Size(max = 255)
    private String baseUrl;

    @NotBlank(message = "model 不能为空")
    @Size(max = 128)
    private String model;

    private Integer enabled = 1;

    /** 1=设为当前用户默认 provider（保存时自动把其他重置为 0） */
    private Integer isDefault = 0;
}
