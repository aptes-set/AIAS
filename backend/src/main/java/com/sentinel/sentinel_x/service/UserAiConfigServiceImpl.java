package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.UserAiConfigDTO;
import com.sentinel.sentinel_x.entity.UserAiConfig;
import com.sentinel.sentinel_x.mapper.UserAiConfigMapper;
import com.sentinel.sentinel_x.util.ApiKeyEncryptor;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.List;

@Service
@RequiredArgsConstructor
public class UserAiConfigServiceImpl implements UserAiConfigService {

    private final UserAiConfigMapper mapper;
    private final ApiKeyEncryptor encryptor;

    @Override
    public List<UserAiConfig> list(Long userId) {
        QueryWrapper<UserAiConfig> w = new QueryWrapper<>();
        w.eq("user_id", userId).orderByAsc("provider");
        List<UserAiConfig> list = mapper.selectList(w);
        for (UserAiConfig c : list) {
            c.setApiKeyEnc(null); // 不外泄密文
        }
        return list;
    }

    @Override
    public UserAiConfig getActiveForCall(Long userId, String provider) {
        if (userId == null || provider == null || provider.isBlank()) return null;
        QueryWrapper<UserAiConfig> w = new QueryWrapper<>();
        w.eq("user_id", userId)
         .eq("provider", provider)
         .eq("enabled", 1)
         .last("LIMIT 1");
        UserAiConfig cfg = mapper.selectOne(w);
        if (cfg == null) return null;
        try {
            cfg.setApiKeyEnc(encryptor.decrypt(cfg.getApiKeyEnc()));
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR,
                "用户 API Key 解密失败，请到「AI 设置」重新配置");
        }
        return cfg;
    }

    @Override
    public UserAiConfig saveOrUpdate(UserAiConfigDTO dto, Long userId) {
        QueryWrapper<UserAiConfig> w = new QueryWrapper<>();
        w.eq("user_id", userId).eq("provider", dto.getProvider());
        UserAiConfig existing = mapper.selectOne(w);

        String encrypted;
        if (dto.getApiKey() != null && !dto.getApiKey().isBlank()) {
            encrypted = encryptor.encrypt(dto.getApiKey());
        } else if (existing != null) {
            encrypted = existing.getApiKeyEnc();
        } else {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "首次配置必须提供 API Key");
        }

        UserAiConfig cfg = existing != null ? existing : new UserAiConfig();
        cfg.setUserId(userId);
        cfg.setProvider(dto.getProvider());
        cfg.setApiKeyEnc(encrypted);
        cfg.setBaseUrl(dto.getBaseUrl());
        cfg.setModel(dto.getModel());
        cfg.setEnabled(dto.getEnabled() != null ? dto.getEnabled() : 1);
        // is_default：dto 传 1 则把该用户其他记录置 0，本条设 1
        Integer isDefault = dto.getIsDefault();
        if (isDefault != null && isDefault == 1) {
            UserAiConfig reset = new UserAiConfig();
            reset.setIsDefault(0);
            mapper.update(reset, new QueryWrapper<UserAiConfig>().eq("user_id", userId));
            cfg.setIsDefault(1);
        } else if (existing == null) {
            cfg.setIsDefault(0);
        }
        if (existing == null) {
            cfg.setCreateTime(LocalDateTime.now());
            mapper.insert(cfg);
        } else {
            cfg.setUpdateTime(LocalDateTime.now());
            mapper.updateById(cfg);
        }
        cfg.setApiKeyEnc(null);
        return cfg;
    }

    @Override
    public UserAiConfig getDefaultForCall(Long userId) {
        if (userId == null) return null;
        // 优先 is_default=1
        QueryWrapper<UserAiConfig> w = new QueryWrapper<>();
        w.eq("user_id", userId).eq("enabled", 1).eq("is_default", 1).last("LIMIT 1");
        UserAiConfig cfg = mapper.selectOne(w);
        // 没有默认，取最早创建的一条（用户还没主动设默认时）
        if (cfg == null) {
            QueryWrapper<UserAiConfig> w2 = new QueryWrapper<>();
            w2.eq("user_id", userId).eq("enabled", 1).orderByAsc("create_time").last("LIMIT 1");
            cfg = mapper.selectOne(w2);
        }
        if (cfg == null) return null;
        try {
            cfg.setApiKeyEnc(encryptor.decrypt(cfg.getApiKeyEnc()));
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR,
                "用户 API Key 解密失败，请到「AI 设置」重新配置");
        }
        return cfg;
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public void setDefault(Long id, Long userId) {
        UserAiConfig cfg = mapper.selectById(id);
        if (cfg == null || !cfg.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "配置不存在或无权操作");
        }
        // 先把该用户所有记录 is_default 置 0
        UserAiConfig reset = new UserAiConfig();
        reset.setIsDefault(0);
        mapper.update(reset, new QueryWrapper<UserAiConfig>().eq("user_id", userId));
        // 再设本条为默认
        cfg.setIsDefault(1);
        cfg.setUpdateTime(LocalDateTime.now());
        mapper.updateById(cfg);
    }

    @Override
    public void delete(Long id, Long userId) {
        UserAiConfig cfg = mapper.selectById(id);
        if (cfg == null || !cfg.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "配置不存在或无权操作");
        }
        mapper.deleteById(id);
    }
}
