package com.sentinel.sentinel_x.config;


import com.google.code.kaptcha.impl.DefaultKaptcha;
import com.google.code.kaptcha.util.Config;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.util.Properties;


@Configuration
public class KaptchaConfig {


    @Bean
    public DefaultKaptcha captchaProducer(){

        Properties properties = new Properties();

        // 图片宽度
        properties.setProperty("kaptcha.image.width","120");

        // 图片高度
        properties.setProperty("kaptcha.image.height","40");

        // 字体大小
        properties.setProperty("kaptcha.textproducer.font.size","32");


        // 验证码长度
        properties.setProperty(
                "kaptcha.textproducer.char.length",
                "4"
        );


        // 字符
        properties.setProperty(
                "kaptcha.textproducer.char.string",
                "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        );


        // 随机源：kaptcha 2.3.2 默认 java.util.Random（可预测），替换为 SecureRandom
        properties.setProperty(
                "kaptcha.textproducer.impl",
                "com.sentinel.sentinel_x.config.SecureTextCreator"
        );


        // 干扰线
        properties.setProperty(
                "kaptcha.obscurificator.impl",
                "com.google.code.kaptcha.impl.WaterRipple"
        );


        Config config = new Config(properties);


        DefaultKaptcha defaultKaptcha = new DefaultKaptcha();

        defaultKaptcha.setConfig(config);


        return defaultKaptcha;
    }
}