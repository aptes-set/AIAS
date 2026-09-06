package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.annotation.RequirePermission;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api")
public class TestController {

    @GetMapping("/welcome")
    public String welcome() {
        return "Welcome to Sentinel!";
    }

    @GetMapping("/user")
    @RequirePermission("user:info")   // 添加这行
    public String user() {
        return SecurityContextHolder
                .getContext()
                .getAuthentication()
                .getName();
    }
}