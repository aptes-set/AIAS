package com.sentinel.sentinel_x.filter;

import com.sentinel.sentinel_x.entity.UserAccount;
import com.sentinel.sentinel_x.mapper.UserAccountMapper;
import com.sentinel.sentinel_x.service.PermissionCacheService;
import com.sentinel.sentinel_x.utils.JwtUtils;
import com.sentinel.sentinel_x.utils.RedisUtils;
import io.jsonwebtoken.Claims;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.stream.Collectors;

@Component
public class JwtAuthenticationFilter extends OncePerRequestFilter {

    private static final String REVOKE_KEY_PREFIX = "revoke:user:";

    private final JwtUtils jwtUtils;
    private final RedisUtils redisUtils;
    private final PermissionCacheService permissionCacheService;
    private final UserAccountMapper userAccountMapper;

    public JwtAuthenticationFilter(JwtUtils jwtUtils, RedisUtils redisUtils,
                                   PermissionCacheService permissionCacheService,
                                   UserAccountMapper userAccountMapper) {
        this.jwtUtils = jwtUtils;
        this.redisUtils = redisUtils;
        this.permissionCacheService = permissionCacheService;
        this.userAccountMapper = userAccountMapper;
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request,
                                    HttpServletResponse response,
                                    FilterChain filterChain)
            throws ServletException, IOException {

        String authorization = request.getHeader("Authorization");

        if (authorization != null && authorization.startsWith("Bearer ")) {
            String token = authorization.substring(7);

            // 黑名单检查
            String black = redisUtils.get("blacklist:" + token);
            if (black != null) {
                response.setStatus(HttpServletResponse.SC_UNAUTHORIZED);
                return;
            }

            Claims claims = jwtUtils.parseToken(token);
            if (claims != null) {
                String type = claims.get("type", String.class);
                if ("access".equals(type)) {
                    String username = claims.getSubject();

                    // 从数据库查询用户状态
                    UserAccount user = userAccountMapper.selectOne(
                            new com.baomidou.mybatisplus.core.conditions.query.QueryWrapper<UserAccount>()
                                    .eq("username", username)
                    );
                    if (user == null || user.getStatus() == null || user.getStatus() != 1 || user.getDeleted() == null || user.getDeleted() != 0) {
                        response.setStatus(HttpServletResponse.SC_UNAUTHORIZED);
                        return;
                    }

                    // ========== 修复：撤销版本检查 ==========
                    // 检查该用户是否被强制下线（密码重置/禁用/删除等）
                    String revokeKey = REVOKE_KEY_PREFIX + user.getId();
                    String revokeVersion = redisUtils.get(revokeKey);
                    if (revokeVersion != null) {
                        // 获取token的签发时间
                        Date issuedAt = claims.getIssuedAt();
                        if (issuedAt != null) {
                            long tokenIssuedTime = issuedAt.getTime();
                            long revokeTime = Long.parseLong(revokeVersion);
                            // P1-9（AUTH 竞态）：撤销时间用毫秒、JWT iat 只有秒精度，
                            // 直接比毫秒会把“同一秒内重新登录拿到的 token”判成已撤销
                            // （改密后立刻重登必 401）。这里把撤销时间对齐到秒再比较。
                            long revokeSecond = (revokeTime / 1000L) * 1000L;
                            // 如果token签发时间早于撤销时间（按秒对齐），则token已失效
                            if (tokenIssuedTime < revokeSecond) {
                                response.setStatus(HttpServletResponse.SC_UNAUTHORIZED);
                                response.setContentType("application/json;charset=UTF-8");
                                response.getWriter().write("{\"code\":401,\"message\":\"token已失效，请重新登录\"}");
                                return;
                            }
                        }
                    }
                    // ========== 修复结束 ==========

                    // 从缓存获取权限列表
                    List<String> perms = permissionCacheService.getPermissions(username);
                    List<SimpleGrantedAuthority> authorities = (perms == null || perms.isEmpty())
                            ? new ArrayList<>()
                            : perms.stream().map(SimpleGrantedAuthority::new).collect(Collectors.toList());

                    UsernamePasswordAuthenticationToken authenticationToken =
                            new UsernamePasswordAuthenticationToken(username, null, authorities);
                    SecurityContextHolder.getContext().setAuthentication(authenticationToken);
                }
            }
        }
        filterChain.doFilter(request, response);
    }
}