package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.entity.UserAccount;
import com.sentinel.sentinel_x.mapper.UserAccountMapper;
import com.sentinel.sentinel_x.utils.RedisUtils;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

import java.util.List;

@Service
@RequiredArgsConstructor
public class PermissionCacheService {

    private final UserPermissionService userPermissionService;
    private final RedisUtils redisUtils;
    private final UserAccountMapper userAccountMapper;
    private static final String EMPTY_FLAG = "EMPTY";

    private static final String PERM_CACHE_PREFIX = "perm:";
    private static final long PERM_CACHE_TTL_SECONDS = 1800; // 30分钟

    // 替换 getPermissions 方法
    public List<String> getPermissions(String username) {
        String cacheKey = PERM_CACHE_PREFIX + username;
        try {
            String cached = redisUtils.get(cacheKey);
            if (cached != null) {
                if (EMPTY_FLAG.equals(cached)) {
                    return List.of();
                }
                if (!cached.isEmpty()) {
                    return List.of(cached.split(","));
                }
                // 旧数据空字符串按未命中处理
            }
        } catch (Exception e) {
            // Redis 异常降级查库
        }

        UserAccount user = userAccountMapper.selectOne(
                new QueryWrapper<UserAccount>().eq("username", username)
        );
        if (user == null) return List.of();

        List<String> permissions = userPermissionService.getPermissionCodes(user.getId());
        try {
            if (permissions.isEmpty()) {
                redisUtils.set(cacheKey, EMPTY_FLAG, PERM_CACHE_TTL_SECONDS);
            } else {
                redisUtils.set(cacheKey, String.join(",", permissions), PERM_CACHE_TTL_SECONDS);
            }
        } catch (Exception ignored) {}
        return permissions;
    }

    public void clearCacheByUsername(String username) {
        redisUtils.delete(PERM_CACHE_PREFIX + username);
    }

    public void clearCacheByUserId(Long userId) {
        UserAccount user = userAccountMapper.selectById(userId);
        if (user != null) {
            clearCacheByUsername(user.getUsername());
        }
    }

    public void clearAllCache() {
        redisUtils.deleteByPattern(PERM_CACHE_PREFIX + "*");
    }
}