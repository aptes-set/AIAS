package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.dto.CredentialDTO;
import com.sentinel.sentinel_x.entity.Credential;
import com.sentinel.sentinel_x.mapper.CredentialMapper;
import com.sentinel.sentinel_x.util.ApiKeyEncryptor;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 凭据保险箱测试（P1 Step 4）。
 *
 * 守住三件事：明文不入库、列表不回显、解析要能还原且只给本人。
 */
class CredentialServiceImplTest {

    private CredentialMapper mapper;
    private ApiKeyEncryptor encryptor;
    private CredentialServiceImpl service;

    private static ApiKeyEncryptor realEncryptor() {
        // 32 字节 Base64（测试用固定 key，不要在生产使用）
        String key = java.util.Base64.getEncoder()
                .encodeToString("0123456789abcdef0123456789abcdef".getBytes());
        return new ApiKeyEncryptor(key);
    }

    @BeforeEach
    void setUp() {
        mapper = mock(CredentialMapper.class);
        encryptor = realEncryptor();
        service = new CredentialServiceImpl(mapper, encryptor);
    }

    private CredentialDTO dto(String kind, Map<String, Object> fields) {
        CredentialDTO d = new CredentialDTO();
        d.setLabel("acme 测试号");
        d.setKind(kind);
        d.setFields(fields);
        return d;
    }

    @Test
    void createStoresCiphertextNotPlaintext() {
        CredentialDTO d = dto("basic", Map.of("username", "alice", "password", "P@ssw0rd!"));

        Credential saved = service.create(d, 1L);

        assertThat(saved.getUserId()).isEqualTo(1L);
        assertThat(saved.getFingerprint()).hasSize(64);
        assertThat(saved.getExpiresAt()).isAfter(LocalDateTime.now().plusDays(29));
        String stored = new String(saved.getEncryptedBlob());
        assertThat(stored).doesNotContain("alice").doesNotContain("P@ssw0rd!");
        verify(mapper).insert(any(Credential.class));
    }

    @Test
    void resolveRoundTrips() {
        CredentialDTO d = dto("bearer", Map.of("token", "abc123"));
        Credential saved = service.create(d, 1L);
        when(mapper.selectById(10L)).thenReturn(saved);
        saved.setId(10L);

        Map<String, Object> fields = service.resolve(10L, 1L);

        assertThat(fields).containsEntry("token", "abc123");
    }

    @Test
    void resolveRejectsOtherUsers() {
        Credential saved = new Credential();
        saved.setId(11L);
        saved.setUserId(2L);
        saved.setEncryptedBlob(encryptor.encrypt("{\"token\":\"x\"}").getBytes());
        when(mapper.selectById(11L)).thenReturn(saved);

        assertThat(service.resolve(11L, 1L)).isNull();
    }

    @Test
    void resolveRejectsExpired() {
        Credential saved = new Credential();
        saved.setId(12L);
        saved.setUserId(1L);
        saved.setEncryptedBlob(encryptor.encrypt("{\"token\":\"x\"}").getBytes());
        saved.setExpiresAt(LocalDateTime.now().minusDays(1));
        when(mapper.selectById(12L)).thenReturn(saved);

        assertThatThrownBy(() -> service.resolve(12L, 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("过期");
    }

    @Test
    void listReturnsMetadataOnly() {
        Credential row = new Credential();
        row.setId(13L);
        row.setUserId(1L);
        row.setLabel("x");
        row.setKind("basic");
        row.setEncryptedBlob("SHOULD_NOT_LEAK".getBytes());
        when(mapper.selectList(any())).thenReturn(List.of(row));

        List<Credential> rows = service.listMine(1L);

        assertThat(rows).hasSize(1);
        assertThat(rows.get(0).getEncryptedBlob()).isNull();
    }

    @Test
    void invalidKindRejected() {
        assertThatThrownBy(() -> service.create(dto("kerberos", Map.of("x", "y")), 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("kind");
        verify(mapper, never()).insert((Credential) any());
    }

    @Test
    void emptyFieldsRejected() {
        assertThatThrownBy(() -> service.create(dto("basic", new LinkedHashMap<>()), 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("fields");
    }

    @Test
    void deleteRejectsOtherUsers() {
        Credential row = new Credential();
        row.setId(14L);
        row.setUserId(2L);
        when(mapper.selectById(14L)).thenReturn(row);

        assertThatThrownBy(() -> service.delete(14L, 1L))
                .isInstanceOf(BusinessException.class)
                .hasMessageContaining("无权");
        verify(mapper, never()).deleteById(14L);
    }

    @Test
    void fingerprintIsStableAndOneWay() {
        String a = CredentialServiceImpl.fingerprint("l", "basic", "secretvalue");
        String b = CredentialServiceImpl.fingerprint("l", "basic", "secretvalue");
        assertThat(a).isEqualTo(b).hasSize(64);
        // 十六进制里会出现数字，所以只断言"不含明文"而不是"不含某个字符"
        assertThat(a).doesNotContain("secretvalue");
    }

    @Test
    void defaultTtlIsThirtyDaysButCanBeDisabled() {
        CredentialDTO d = dto("basic", Map.of("u", "1"));
        d.setExpiresInDays(0);
        Credential saved = service.create(d, 1L);
        assertThat(saved.getExpiresAt()).isNull();
    }

    @Test
    void resolveByLabelOnlyForOwnerAndDecrypts() {
        CredentialDTO d = dto("basic", Map.of("username", "alice", "password", "P@ss"));
        Credential saved = service.create(d, 7L);
        saved.setId(21L);
        when(mapper.selectOne(any())).thenReturn(saved);
        when(mapper.selectById(21L)).thenReturn(saved);

        Map<String, Object> fields = service.resolveByLabel(d.getLabel(), "basic", 7L);
        assertThat(fields).containsEntry("username", "alice").containsEntry("password", "P@ss");
        assertThat(service.resolveByLabel(d.getLabel(), "basic", 8L)).isNull();
        assertThat(service.resolveByLabel("", "basic", 7L)).isNull();
    }
}
