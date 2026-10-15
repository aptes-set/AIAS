package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.dto.UserAiConfigDTO;
import com.sentinel.sentinel_x.entity.UserAiConfig;

import java.util.List;

public interface UserAiConfigService {

    /** 用户所有配置（不返回 key） */
    List<UserAiConfig> list(Long userId);

    /**
     * 供内部调用：返回的 UserAiConfig.apiKeyEnc 已被替换为明文 key。
     * 无匹配配置时返回 null。
     */
    UserAiConfig getActiveForCall(Long userId, String provider);

    /**
     * 供内部调用：返回当前用户的「默认」AI 配置（is_default=1）；
     * 若无默认但有配置，则返回最早创建的一条；无任何配置返回 null。
     * 返回对象的 apiKeyEnc 已解密为明文 key。
     */
    UserAiConfig getDefaultForCall(Long userId);

    /** 新增或更新（按 user_id + provider 唯一） */
    UserAiConfig saveOrUpdate(UserAiConfigDTO dto, Long userId);

    /** 删除 */
    void delete(Long id, Long userId);

    /** 把指定配置设为用户默认（同 user 其他记录 is_default 置 0） */
    void setDefault(Long id, Long userId);
}
