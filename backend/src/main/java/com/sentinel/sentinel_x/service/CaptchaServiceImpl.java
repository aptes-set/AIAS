package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.config.CaptchaGenerator;
import com.sentinel.sentinel_x.utils.CaptchaResult;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.data.redis.core.RedisTemplate;
import org.springframework.stereotype.Service;

import javax.imageio.ImageIO;
import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.util.Base64;
import java.util.UUID;
import java.util.concurrent.TimeUnit;

@Service
@RequiredArgsConstructor
@Slf4j
public class CaptchaServiceImpl implements CaptchaService {

    private final CaptchaGenerator captchaGenerator;
    private final RedisTemplate<String, String> redisTemplate;
    private static final String PREFIX = "captcha:";

    @Override
    public CaptchaResult createCaptcha() {
        String text = captchaGenerator.createText();
        BufferedImage image = captchaGenerator.createImage(text);
        String captchaId = UUID.randomUUID().toString();

        redisTemplate.opsForValue().set(PREFIX + captchaId, text, 5, TimeUnit.MINUTES);
        String base64 = imageToBase64(image);

        CaptchaResult result = new CaptchaResult();
        result.setCaptchaId(captchaId);
        result.setImage(base64);
        return result;
    }

    @Override
    public void verifyCaptcha(String captchaId, String code) {
        String key = PREFIX + captchaId;
        // 原子获取并删除，避免并发重用
        String realCode = redisTemplate.opsForValue().getAndDelete(key);
        if (realCode == null) {
            throw new BusinessException(ErrorCode.CAPTCHA_ERROR, "验证码已失效");
        }
        if (!realCode.equalsIgnoreCase(code)) {
            throw new BusinessException(ErrorCode.CAPTCHA_ERROR, "验证码错误");
        }
    }

    private String imageToBase64(BufferedImage image) {
        try {
            ByteArrayOutputStream output = new ByteArrayOutputStream();
            ImageIO.write(image, "png", output);
            return Base64.getEncoder().encodeToString(output.toByteArray());
        } catch (Exception e) {
            throw new RuntimeException("验证码生成失败");
        }
    }
}