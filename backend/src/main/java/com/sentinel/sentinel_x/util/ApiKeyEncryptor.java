package com.sentinel.sentinel_x.util;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.Base64;

/**
 * AES-256-GCM 加解密（用户 API Key 存储）。
 * 密文格式：base64( iv[12] || ciphertext || tag[16] )
 * Master Key 从 .env 的 AI_CONFIG_ENCRYPT_KEY 读取（Base64 编码的 32 字节）。
 */
@Component
public class ApiKeyEncryptor {

    private static final int IV_LEN = 12;
    private static final int TAG_BITS = 128;
    private static final String ALGO = "AES/GCM/NoPadding";

    private final SecretKeySpec keySpec;
    private final SecureRandom rng = new SecureRandom();

    public ApiKeyEncryptor(@Value("${ai.config.encrypt-key}") String masterKeyB64) {
        if (masterKeyB64 == null || masterKeyB64.isBlank()) {
            throw new IllegalStateException(
                "AI_CONFIG_ENCRYPT_KEY 未配置，请用 openssl rand -base64 32 生成后注入 .env");
        }
        byte[] keyBytes;
        try {
            keyBytes = Base64.getDecoder().decode(masterKeyB64);
        } catch (Exception e) {
            throw new IllegalStateException("AI_CONFIG_ENCRYPT_KEY 不是合法 Base64");
        }
        if (keyBytes.length != 32) {
            throw new IllegalStateException(
                "AI_CONFIG_ENCRYPT_KEY 解码后必须 32 字节，当前 " + keyBytes.length);
        }
        this.keySpec = new SecretKeySpec(keyBytes, "AES");
    }

    public String encrypt(String plain) {
        if (plain == null) return null;
        try {
            byte[] iv = new byte[IV_LEN];
            rng.nextBytes(iv);
            Cipher cipher = Cipher.getInstance(ALGO);
            cipher.init(Cipher.ENCRYPT_MODE, keySpec, new GCMParameterSpec(TAG_BITS, iv));
            byte[] ct = cipher.doFinal(plain.getBytes(StandardCharsets.UTF_8));
            byte[] out = new byte[IV_LEN + ct.length];
            System.arraycopy(iv, 0, out, 0, IV_LEN);
            System.arraycopy(ct, 0, out, IV_LEN, ct.length);
            return Base64.getEncoder().encodeToString(out);
        } catch (Exception e) {
            throw new IllegalStateException("API Key 加密失败: " + e.getMessage(), e);
        }
    }

    public String decrypt(String cipherB64) {
        if (cipherB64 == null) return null;
        try {
            byte[] in = Base64.getDecoder().decode(cipherB64);
            if (in.length < IV_LEN + 16) throw new IllegalArgumentException("密文过短");
            byte[] iv = new byte[IV_LEN];
            System.arraycopy(in, 0, iv, 0, IV_LEN);
            byte[] ct = new byte[in.length - IV_LEN];
            System.arraycopy(in, IV_LEN, ct, 0, ct.length);
            Cipher cipher = Cipher.getInstance(ALGO);
            cipher.init(Cipher.DECRYPT_MODE, keySpec, new GCMParameterSpec(TAG_BITS, iv));
            return new String(cipher.doFinal(ct), StandardCharsets.UTF_8);
        } catch (Exception e) {
            throw new IllegalStateException("API Key 解密失败: " + e.getMessage(), e);
        }
    }
}
