package com.sentinel.sentinel_x.config;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.entity.UserAiConfig;
import com.sentinel.sentinel_x.mapper.UserAiConfigMapper;
import com.sentinel.sentinel_x.util.ApiKeyEncryptor;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.List;

@Component
@Order(2)
@RequiredArgsConstructor
@Slf4j
public class AiConfigKeyRotationRunner implements ApplicationRunner {

    private final UserAiConfigMapper userAiConfigMapper;

    @Value("${ai.config.encrypt-key:}")
    private String newKeyB64;

    @Override
    public void run(ApplicationArguments args) {
        if (!"true".equalsIgnoreCase(System.getenv("MIGRATE_AI_CONFIG_KEY"))) {
            return;
        }
        String oldKeyB64 = System.getenv("OLD_AI_CONFIG_ENCRYPT_KEY");
        if (oldKeyB64 == null || oldKeyB64.isBlank() || newKeyB64 == null || newKeyB64.isBlank()) {
            log.warn("MIGRATE_AI_CONFIG_KEY=true 但 OLD/NEW 密钥缺失，跳过");
            return;
        }
        ApiKeyEncryptor oldEnc = new ApiKeyEncryptor(oldKeyB64);
        ApiKeyEncryptor newEnc = new ApiKeyEncryptor(newKeyB64);
        List<UserAiConfig> all = userAiConfigMapper.selectList(new QueryWrapper<>());
        int migrated = 0, skipped = 0;
        for (UserAiConfig cfg : all) {
            String enc = cfg.getApiKeyEnc();
            if (enc == null || enc.isBlank()) { skipped++; continue; }
            try {
                String plain = oldEnc.decrypt(enc);
                if (plain == null) { skipped++; continue; }
                cfg.setApiKeyEnc(newEnc.encrypt(plain));
                userAiConfigMapper.updateById(cfg);
                migrated++;
            } catch (Exception e) {
                log.warn("跳过 user_ai_config id={}：{}", cfg.getId(), e.getMessage());
                skipped++;
            }
        }
        log.info("AI_CONFIG_KEY 轮换完成：migrated={}, skipped={}", migrated, skipped);
        log.warn("请立即从 .env 移除 MIGRATE_AI_CONFIG_KEY 与 OLD_AI_CONFIG_ENCRYPT_KEY 并重启 backend");
    }
}
