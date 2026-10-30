package com.sentinel.sentinel_x.utils;

import io.jsonwebtoken.Claims;
import io.jsonwebtoken.JwtBuilder;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.nio.charset.StandardCharsets;
import java.util.Date;
import java.util.UUID;

@Component
public class JwtUtils {

    private final String secret;
    private final Long accessTokenExpireTime;
    private final Long refreshTokenExpireTime;

    public JwtUtils(
            @Value("${jwt.secret}") String secret,
            @Value("${jwt.access-expire-time}") Long accessTokenExpireTime,
            @Value("${jwt.refresh-expire-time}") Long refreshTokenExpireTime
    ) {
        this.secret = secret;
        this.accessTokenExpireTime = accessTokenExpireTime;
        this.refreshTokenExpireTime = refreshTokenExpireTime;
    }

    // 生成 access token（包含签发时间，用于撤销检查）
    public String generateAccessToken(String username) {
        Date now = new Date();
        Date expireDate = new Date(now.getTime() + accessTokenExpireTime);
        JwtBuilder jwtBuilder = Jwts.builder();
        jwtBuilder
                .id(UUID.randomUUID().toString())  // jti：保证每次签发唯一（轮换/撤销依赖）
                .subject(username)
                .claim("type", "access")
                .issuedAt(now)  // 添加签发时间
                .expiration(expireDate)
                .signWith(Keys.hmacShaKeyFor(secret.getBytes(StandardCharsets.UTF_8)));
        return jwtBuilder.compact();
    }

    public String generateRefreshToken(String username) {
        Date now = new Date();
        Date expireDate = new Date(now.getTime() + refreshTokenExpireTime);
        JwtBuilder jwtBuilder = Jwts.builder();
        jwtBuilder
                .id(UUID.randomUUID().toString())  // jti：否则同一秒内轮换会生成相同 token
                .subject(username)
                .claim("type", "refresh")
                .issuedAt(now)  // 添加签发时间
                .expiration(expireDate)
                .signWith(Keys.hmacShaKeyFor(secret.getBytes(StandardCharsets.UTF_8)));
        return jwtBuilder.compact();
    }

    public Claims parseToken(String token) {
        try {
            return Jwts.parser()
                    .verifyWith(Keys.hmacShaKeyFor(secret.getBytes(StandardCharsets.UTF_8)))
                    .build()
                    .parseSignedClaims(token)
                    .getPayload();
        } catch (Exception e) {
            return null;
        }
    }
}