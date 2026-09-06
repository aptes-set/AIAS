package com.sentinel.sentinel_x.controller;


import com.sentinel.sentinel_x.service.CaptchaService;
import com.sentinel.sentinel_x.utils.CaptchaResult;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/captcha")
@RequiredArgsConstructor

public class CaptchaController {

    private final CaptchaService captchaService;



    @GetMapping
    public CaptchaResult captcha(){


        return captchaService.createCaptcha();

    }

}
