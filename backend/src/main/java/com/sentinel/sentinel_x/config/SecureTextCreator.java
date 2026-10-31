package com.sentinel.sentinel_x.config;

import com.google.code.kaptcha.text.impl.DefaultTextCreator;

import java.security.SecureRandom;

/**
 * 替代 kaptcha 2.3.2 的 java.util.Random 文本生成器（GHSA-8q89-pwhh-7wfq）。
 *
 * <p>保持与 DefaultTextCreator 相同的配置项（长度/字符集），只把随机源换成
 * SecureRandom；不改变验证码接口与前端行为。</p>
 */
public class SecureTextCreator extends DefaultTextCreator {

    private static final SecureRandom RANDOM = new SecureRandom();

    @Override
    public String getText() {
        int length = getConfig().getTextProducerCharLength();
        char[] chars = getConfig().getTextProducerCharString();
        if (chars == null || chars.length == 0) {
            chars = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789".toCharArray();
        }
        StringBuilder text = new StringBuilder(length);
        for (int i = 0; i < length; i++) {
            text.append(chars[RANDOM.nextInt(chars.length)]);
        }
        return text.toString();
    }
}
