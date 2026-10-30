package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.dto.CredentialDTO;
import com.sentinel.sentinel_x.entity.Credential;

import java.util.List;
import java.util.Map;

/**
 * 凭据保险箱服务（P1 Step 4）。
 *
 * <p>对外只给元数据；明文只在 {@link #resolve(Long, Long)} 里返回，且仅供内部接口调用。</p>
 */
public interface CredentialService {

    /** 新建（加密存储），返回不含密文的实体 */
    Credential create(CredentialDTO dto, Long userId);

    /** 列表：只返回 id/label/kind/fingerprint/expiresAt 等元数据 */
    List<Credential> listMine(Long userId);

    /** 删除（幂等） */
    boolean delete(Long id, Long userId);

    /**
     * 解析明文（**仅内部接口**）：调用方必须写审计。
     *
     * @return 明文字段；不存在/不属于该用户返回 null
     */
    Map<String, Object> resolve(Long id, Long userId);

    /**
     * 按 label（+ 可选 kind）解析明文——凭据经纪用：任务里只有 principal 标签，
     * 没有 credential id；找不到/不属于该用户返回 null。
     */
    Map<String, Object> resolveByLabel(String label, String kind, Long userId);
}
