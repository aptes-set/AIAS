package com.sentinel.sentinel_x.utils;

import jakarta.servlet.http.HttpServletRequest;

import java.net.InetAddress;

/**
 * 客户端 IP 解析。
 *
 * 只有当直连对端是回环/私网（即受信反向代理，如本项目的 nginx）时才采信
 * X-Real-IP / X-Forwarded-For；直连公网客户端伪造这些头一律忽略。
 * 优先 X-Real-IP（nginx 用 $remote_addr 覆盖，客户端不可控），
 * 其次 XFF 的最后一个地址（代理追加的真实对端），绝不取第一个。
 */
public final class IpUtils {

    private IpUtils() {
    }

    public static String getClientIp(HttpServletRequest request) {
        String remote = request.getRemoteAddr();
        if (!isTrustedProxy(remote)) {
            return remote;
        }
        String realIp = firstHeaderValue(request.getHeader("X-Real-IP"));
        if (realIp != null) {
            return realIp;
        }
        String xff = request.getHeader("X-Forwarded-For");
        if (xff != null && !xff.isBlank()) {
            String[] parts = xff.split(",");
            for (int i = parts.length - 1; i >= 0; i--) {
                String candidate = parts[i].trim();
                if (!candidate.isEmpty() && !"unknown".equalsIgnoreCase(candidate)) {
                    return candidate;
                }
            }
        }
        return remote;
    }

    private static String firstHeaderValue(String header) {
        if (header == null || header.isBlank() || "unknown".equalsIgnoreCase(header)) {
            return null;
        }
        int comma = header.indexOf(',');
        String value = (comma >= 0 ? header.substring(0, comma) : header).trim();
        return value.isEmpty() ? null : value;
    }

    private static boolean isTrustedProxy(String remote) {
        if (remote == null || remote.isBlank()) {
            return false;
        }
        if ("127.0.0.1".equals(remote) || "::1".equals(remote) || "0:0:0:0:0:0:0:1".equals(remote)) {
            return true;
        }
        try {
            InetAddress addr = InetAddress.getByName(remote);
            return addr.isLoopbackAddress() || addr.isSiteLocalAddress();
        } catch (Exception e) {
            return false;
        }
    }
}
