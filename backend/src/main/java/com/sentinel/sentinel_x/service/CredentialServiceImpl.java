package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.CredentialDTO;
import com.sentinel.sentinel_x.entity.Credential;
import com.sentinel.sentinel_x.mapper.CredentialMapper;
import com.sentinel.sentinel_x.util.ApiKeyEncryptor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * 凭据保险箱实现（P1 Step 4）。
 *
 * <p>三个必须守住的东西：</p>
 * <ol>
 *   <li>明文只存在于 <b>加密前</b> 与 <b>resolve 返回</b> 两个瞬间，不落日志、不进列表；</li>
 *   <li>指纹用 sha256(label|kind|secret)，可去重、可审计、不可逆；</li>
 *   <li>列表查询<b>不 select encrypted_blob</b>，从 SQL 层就不把密文带出来。</li>
 * </ol>
 */
@Service
public class CredentialServiceImpl implements CredentialService {

    static final Set<String> KINDS = Set.of("basic", "bearer", "cookie", "ssh", "aws_key", "api_key");
    static final int DEFAULT_TTL_DAYS = 30;

    private static final String[] META_COLUMNS = {
            "id", "user_id", "engagement_id", "label", "kind",
            "fingerprint", "expires_at", "create_time", "update_time"
    };

    private final CredentialMapper mapper;
    private final ApiKeyEncryptor encryptor;
    private final ObjectMapper objectMapper = new ObjectMapper();

    public CredentialServiceImpl(CredentialMapper mapper, ApiKeyEncryptor encryptor) {
        this.mapper = mapper;
        this.encryptor = encryptor;
    }

    @Override
    @Transactional
    public Credential create(CredentialDTO dto, Long userId) {
        String kind = dto.getKind() == null ? "" : dto.getKind().trim().toLowerCase(Locale.ROOT);
        if (!KINDS.contains(kind)) {
            throw new BusinessException(ErrorCode.PARAM_ERROR,
                    "kind 只能是 " + String.join("/", KINDS));
        }
        Map<String, Object> fields = dto.getFields();
        if (fields == null || fields.isEmpty()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "fields 不能为空");
        }
        String plain;
        try {
            plain = objectMapper.writeValueAsString(fields);
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "fields 无法序列化");
        }

        Credential entity = new Credential();
        entity.setUserId(userId);
        entity.setEngagementId(dto.getEngagementId());
        entity.setLabel(dto.getLabel().trim());
        entity.setKind(kind);
        entity.setEncryptedBlob(encryptor.encrypt(plain).getBytes(StandardCharsets.UTF_8));
        entity.setFingerprint(fingerprint(entity.getLabel(), kind, plain));
        int days = dto.getExpiresInDays() == null ? DEFAULT_TTL_DAYS : dto.getExpiresInDays();
        entity.setExpiresAt(days <= 0 ? null : LocalDateTime.now().plusDays(days));
        mapper.insert(entity);
        return entity;
    }

    @Override
    public List<Credential> listMine(Long userId) {
        QueryWrapper<Credential> wrapper = new QueryWrapper<>();
        wrapper.select(META_COLUMNS).eq("user_id", userId).orderByDesc("create_time");
        List<Credential> rows = mapper.selectList(wrapper);
        List<Credential> out = new ArrayList<>(rows.size());
        for (Credential row : rows) {
            row.setEncryptedBlob(null); // 双保险：即使 select 变了也不外露
            out.add(row);
        }
        return out;
    }

    @Override
    @Transactional
    public boolean delete(Long id, Long userId) {
        Credential entity = mapper.selectById(id);
        if (entity == null) {
            return false;
        }
        if (!entity.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "无权删除该凭据");
        }
        mapper.deleteById(id);
        return true;
    }

    @Override
    public Map<String, Object> resolve(Long id, Long userId) {
        Credential entity = mapper.selectById(id);
        if (entity == null) {
            return null;
        }
        if (userId != null && !entity.getUserId().equals(userId)) {
            return null;
        }
        if (entity.getExpiresAt() != null && entity.getExpiresAt().isBefore(LocalDateTime.now())) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "凭据已过期");
        }
        if (entity.getEncryptedBlob() == null) {
            return null;
        }
        String plain = encryptor.decrypt(new String(entity.getEncryptedBlob(), StandardCharsets.UTF_8));
        try {
            return objectMapper.readValue(plain, new TypeReference<LinkedHashMap<String, Object>>() {
            });
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "凭据解密后格式异常");
        }
    }

    @Override
    public Map<String, Object> resolveByLabel(String label, String kind, Long userId) {
        if (label == null || label.isBlank() || userId == null) {
            return null;
        }
        QueryWrapper<Credential> wrapper = new QueryWrapper<>();
        wrapper.eq("user_id", userId)
                .eq("label", label.trim());
        if (kind != null && !kind.isBlank()) {
            wrapper.eq("kind", kind.trim());
        }
        wrapper.orderByDesc("create_time").last("LIMIT 1");
        Credential entity = mapper.selectOne(wrapper);
        return entity == null ? null : resolve(entity.getId(), userId);
    }

    // ---------------------------------------------------------------- 内部

    static String fingerprint(String label, String kind, String plain) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] raw = digest.digest((label + "|" + kind + "|" + plain).getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder(raw.length * 2);
            for (byte b : raw) {
                sb.append(String.format("%02x", b));
            }
            return sb.toString();
        } catch (Exception e) {
            throw new IllegalStateException("fingerprint 计算失败", e);
        }
    }
}
