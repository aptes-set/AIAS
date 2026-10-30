package com.sentinel.sentinel_x.utils;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;

import java.net.InetAddress;
import java.net.URI;
import java.util.Locale;

/**
 * 出站目标校验（Crawler / 内部抓取）。
 *
 * 默认拒绝回环、私网、链路本地、多播、未指定地址；云元数据地址永远拒绝。
 * 内网靶场需要时通过 {@code crawler.allow-internal=true} 显式放开，
 * 但不能放开元数据地址。
 */
public final class OutboundGuard {

    private OutboundGuard() {
    }

    public static void check(String url, boolean allowInternal) {
        if (url == null || url.isBlank()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "URL 不能为空");
        }
        URI uri;
        try {
            uri = URI.create(url);
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "URL 解析失败");
        }
        String scheme = uri.getScheme();
        if (scheme == null
                || (!"http".equalsIgnoreCase(scheme) && !"https".equalsIgnoreCase(scheme))) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "仅支持 http/https");
        }
        String host = uri.getHost();
        if (host == null || host.isBlank()) {
            String authority = uri.getAuthority();
            if (authority != null) {
                int at = authority.indexOf('@');
                if (at >= 0) {
                    authority = authority.substring(at + 1);
                }
                int colon = authority.indexOf(':');
                host = colon > 0 ? authority.substring(0, colon) : authority;
            }
        }
        if (host == null || host.isBlank()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "无效 URL");
        }
        host = host.toLowerCase(Locale.ROOT);
        if (host.equals("169.254.169.254") || host.equals("metadata.google.internal")
                || host.equals("100.100.100.200")) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "禁止访问云元数据地址");
        }

        InetAddress[] addresses;
        try {
            addresses = InetAddress.getAllByName(host);
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "主机无法解析: " + host);
        }
        for (InetAddress addr : addresses) {
            String ip = addr.getHostAddress();
            if (ip.startsWith("169.254.") || ip.equals("100.100.100.200")) {
                throw new BusinessException(ErrorCode.NO_PERMISSION, "禁止访问链路本地/元数据地址");
            }
            if (addr.isAnyLocalAddress() || addr.isLoopbackAddress()
                    || addr.isLinkLocalAddress() || addr.isMulticastAddress()
                    || addr.isSiteLocalAddress()) {
                if (!allowInternal) {
                    throw new BusinessException(ErrorCode.NO_PERMISSION,
                            "禁止访问内网地址（如为授权靶场请设置 crawler.allow-internal=true）");
                }
            }
        }
    }
}
