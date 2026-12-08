package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.*;
import com.sentinel.sentinel_x.entity.UserAccount;
import com.sentinel.sentinel_x.entity.UserRole;
import com.sentinel.sentinel_x.entity.Role;
import com.sentinel.sentinel_x.mapper.UserAccountMapper;
import com.sentinel.sentinel_x.mapper.UserRoleMapper;
import com.sentinel.sentinel_x.mapper.RoleMapper;
import com.sentinel.sentinel_x.utils.JwtUtils;
import com.sentinel.sentinel_x.utils.RedisUtils;
import io.jsonwebtoken.Claims;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.LocalDateTime;
import java.util.Date;
import java.util.List;
import java.util.UUID;

@Service
public class UserAccountServiceImpl implements UserAccountService {

    private static final String REFRESH_KEY_PREFIX = "refresh:";
    private static final String BLACKLIST_KEY_PREFIX = "blacklist:";
    private static final String LOGIN_FAIL_PREFIX = "login:fail:";
    private static final String PERM_CACHE_PREFIX = "perm:";
    private static final String LOGIN_LOCK_PREFIX = "lock:login:";
    private static final String EMPTY_PERM_FLAG = "EMPTY";
    private static final String REVOKE_KEY_PREFIX = "revoke:user:";
    private static final long REFRESH_TOKEN_TTL_SECONDS = 604800; // 7天
    private static final long PERM_CACHE_TTL_SECONDS = 1800; // 30分钟
    private static final int MAX_FAIL_COUNT = 5;
    private static final int MAX_IP_FAIL_COUNT = 30;
    private static final long FAIL_WINDOW_SECONDS = 300; // 5分钟

    private static final String SESSION_USER_PREFIX = "session:user:";
    private static final String SESSION_DEVICE_PREFIX = "session:device:";
    private static final int MAX_DEVICE_ACCOUNTS = 3;

    private final UserAccountMapper userAccountMapper;
    private final RoleMapper roleMapper;
    private final UserRoleMapper userRoleMapper;
    private final BCryptPasswordEncoder passwordEncoder;
    private final JwtUtils jwtUtils;
    private final RedisUtils redisUtils;
    private final UserPermissionService userPermissionService;
    private final CaptchaService captchaService;

    public UserAccountServiceImpl(UserAccountMapper userAccountMapper,
                                  BCryptPasswordEncoder passwordEncoder,
                                  JwtUtils jwtUtils,
                                  RedisUtils redisUtils,
                                  UserPermissionService userPermissionService,
                                  CaptchaService captchaService,
                                  RoleMapper roleMapper,
                                  UserRoleMapper userRoleMapper) {
        this.userAccountMapper = userAccountMapper;
        this.passwordEncoder = passwordEncoder;
        this.jwtUtils = jwtUtils;
        this.redisUtils = redisUtils;
        this.userPermissionService = userPermissionService;
        this.captchaService = captchaService;
        this.roleMapper = roleMapper;
        this.userRoleMapper = userRoleMapper;
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public String register(UserAccount userAccount, String captchaId, String captchaCode) {
        captchaService.verifyCaptcha(captchaId, captchaCode);

        QueryWrapper<UserAccount> queryWrapper = new QueryWrapper<>();
        queryWrapper.eq("username", userAccount.getUsername());
        UserAccount existUserAccount = userAccountMapper.selectOne(queryWrapper);
        if (existUserAccount != null) {
            throw new BusinessException(ErrorCode.USER_EXIST, "用户名已经存在");
        }
        userAccount.setCreateTime(LocalDateTime.now());
        userAccount.setStatus(1);
        userAccount.setDeleted(0);
        String password = passwordEncoder.encode(userAccount.getPassword());
        userAccount.setPassword(password);
        try {
            userAccountMapper.insert(userAccount);
        } catch (org.springframework.dao.DuplicateKeyException e) {
            // 并发注册同名账号：数据库 username 唯一索引兜底，先查后插的竞态在这里拦截
            throw new BusinessException(ErrorCode.USER_EXIST, "用户名已经存在");
        }
        // 自动分配默认 USER 角色（否则新用户无任何权限，所有接口 403）
        Role userRole = roleMapper.selectOne(
                new QueryWrapper<Role>().eq("role_code", "USER"));
        if (userRole != null) {
            UserRole ur = new UserRole();
            ur.setUserId(userAccount.getId());
            ur.setRoleId(userRole.getId());
            ur.setCreateTime(LocalDateTime.now());
            userRoleMapper.insert(ur);
        }
        return "register success";
    }

    @Override
    public LoginResponseDTO login(LoginDTO loginDTO, LoginContextDTO loginContextDTO) {
        // 1. 验证图形验证码
        captchaService.verifyCaptcha(loginDTO.getCaptchaId(), loginDTO.getCaptchaCode());

        // 1.5 失败次数锁定：按 username+IP 与 IP 双维度，避免只按 username
        // 被攻击者用来定向锁死 admin（原来任何人可 5 次错误锁死任意账号）。
        String clientIp = loginContextDTO == null ? "" : loginContextDTO.getIp();
        String ipHash = sha256Hex(clientIp == null ? "" : clientIp).substring(0, 16);
        String failKeyPre = LOGIN_FAIL_PREFIX + loginDTO.getUsername() + ":" + ipHash;
        String ipFailKey = LOGIN_FAIL_PREFIX + "ip:" + ipHash;
        if (isLocked(failKeyPre, MAX_FAIL_COUNT) || isLocked(ipFailKey, MAX_IP_FAIL_COUNT)) {
            throw new BusinessException(ErrorCode.PASSWORD_ERROR,
                    "登录失败次数过多，请 5 分钟后再试");
        }

        // 2. 查询用户
        QueryWrapper<UserAccount> queryWrapper = new QueryWrapper<>();
        queryWrapper.eq("username", loginDTO.getUsername());
        UserAccount existUserAccount = userAccountMapper.selectOne(queryWrapper);
        if (existUserAccount == null) {
            incrementFailCount(loginDTO.getUsername(), clientIp);
            throw new BusinessException(ErrorCode.USER_NOT_FOUND, "用户名或密码错误");
        }

        // 3. 检查用户状态
        if (existUserAccount.getStatus() == null || existUserAccount.getStatus() != 1) {
            throw new BusinessException(ErrorCode.USER_NOT_FOUND, "用户已被禁用");
        }
        if (existUserAccount.getDeleted() != null && existUserAccount.getDeleted() != 0) {
            throw new BusinessException(ErrorCode.USER_NOT_FOUND, "用户已不存在");
        }

        // 4. 验证密码
        if (!passwordEncoder.matches(loginDTO.getPassword(), existUserAccount.getPassword())) {
            incrementFailCount(loginDTO.getUsername(), clientIp);
            throw new BusinessException(ErrorCode.PASSWORD_ERROR, "用户名或密码错误");
        }

        // 5. 清除失败计数（该账号+IP 与 IP 维度）
        redisUtils.delete(failKeyPre);
        redisUtils.delete(ipFailKey);

        // 6. 生成设备标识
        String deviceId = generateDeviceId(loginContextDTO);

        // 7. 使用分布式锁保护设备会话检查和设置
        String lockKey = LOGIN_LOCK_PREFIX + loginDTO.getUsername();
        String lockValue = UUID.randomUUID().toString();
        boolean locked = redisUtils.tryLock(lockKey, lockValue, 10);
        if (!locked) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "系统繁忙，请稍后重试");
        }

        try {
            // 8. 检查该设备已登录账户数
            String deviceKey = SESSION_DEVICE_PREFIX + deviceId;
            Long deviceAccountCount = redisUtils.getSetSize(deviceKey);
            if (deviceAccountCount != null && deviceAccountCount >= MAX_DEVICE_ACCOUNTS) {
                Boolean isMember = redisUtils.isMember(deviceKey, String.valueOf(existUserAccount.getId()));
                if (isMember == null || !isMember) {
                    throw new BusinessException(ErrorCode.NO_PERMISSION, "当前设备登录账户数已达上限");
                }
            }

            // 9. 检查账户是否已在其他设备登录，若已登录则踢掉旧会话
            String userSessionKey = SESSION_USER_PREFIX + existUserAccount.getId();
            String existingDeviceId = redisUtils.get(userSessionKey);
            if (existingDeviceId != null && !existingDeviceId.isEmpty() && !existingDeviceId.equals(deviceId)) {
                // 踢掉旧设备：删除旧设备的 refresh token 和会话记录
                String oldDeviceKey = SESSION_DEVICE_PREFIX + existingDeviceId;
                redisUtils.removeFromSet(oldDeviceKey, String.valueOf(existUserAccount.getId()));
                // 删除旧 refresh token
                redisUtils.delete(REFRESH_KEY_PREFIX + existUserAccount.getUsername());
                // 可选：记录日志
            }

            // 10. 存储会话并同步设备集合过期时间
            redisUtils.set(userSessionKey, deviceId, REFRESH_TOKEN_TTL_SECONDS);
            redisUtils.addToSet(deviceKey, String.valueOf(existUserAccount.getId()));
            redisUtils.expire(deviceKey, 7 * 24 * 3600); // 与用户会话一致
        } finally {
            redisUtils.unlock(lockKey, lockValue);
        }

        // 11. 生成 token
        String username = existUserAccount.getUsername();
        Long userId = existUserAccount.getId();
        String accessToken = jwtUtils.generateAccessToken(username);
        String refreshToken = jwtUtils.generateRefreshToken(username);

        // 12. 存储 refresh token（用于后续校验和轮换）
        redisUtils.set(REFRESH_KEY_PREFIX + username, refreshToken, REFRESH_TOKEN_TTL_SECONDS);

        // 13. 权限缓存
        List<String> permissions = userPermissionService.getPermissionCodes(userId);
        if (permissions.isEmpty()) {
            redisUtils.set(PERM_CACHE_PREFIX + username, EMPTY_PERM_FLAG, PERM_CACHE_TTL_SECONDS);
        } else {
            redisUtils.set(PERM_CACHE_PREFIX + username, String.join(",", permissions), PERM_CACHE_TTL_SECONDS);
        }

        // 14. 更新登录信息
        // 浏览器 UA 可能远超列宽（headless/移动端 UA 常见 200+ 字符），这里按列宽截断，
        // 避免一次合法登录因为 device_code 截断异常直接 500。
        existUserAccount.setLastLoginIp(truncate(loginContextDTO.getIp(), 64));
        existUserAccount.setDeviceCode(truncate(loginContextDTO.getDeviceCode(), 512));
        existUserAccount.setLastLoginTime(LocalDateTime.now());
        userAccountMapper.updateById(existUserAccount);

        // 15. 首次登录/被重置密码的用户返回强制改密标志，前端据此跳转修改密码页
        boolean mustChange = existUserAccount.getMustChangePassword() != null
                && existUserAccount.getMustChangePassword() == 1;
        return new LoginResponseDTO(accessToken, refreshToken, username, mustChange);
    }

    @Override
    public Long getUserIdByUsername(String username) {
        QueryWrapper<UserAccount> wrapper = new QueryWrapper<>();
        wrapper.eq("username", username);
        UserAccount user = userAccountMapper.selectOne(wrapper);
        return user != null ? user.getId() : null;
    }

    @Override
    public LoginResponseDTO refreshToken(String refreshToken) {
        if (refreshToken == null || refreshToken.isEmpty()) {
            throw new BusinessException(ErrorCode.TOKEN_INVALID, "refreshToken不存在");
        }

        Claims claims = jwtUtils.parseToken(refreshToken);
        if (claims == null) {
            throw new BusinessException(ErrorCode.TOKEN_INVALID, "refreshToken无效");
        }

        String type = claims.get("type", String.class);
        if (!"refresh".equals(type)) {
            throw new BusinessException(ErrorCode.TOKEN_INVALID, "Token类型错误");
        }

        String username = claims.getSubject();
        String refreshKey = REFRESH_KEY_PREFIX + username;
        String redisToken = redisUtils.get(refreshKey);
        if (redisToken == null || !refreshToken.equals(redisToken)) {
            throw new BusinessException(ErrorCode.TOKEN_INVALID, "refresh token不存在或已失效");
        }

        // 检查用户状态
        UserAccount user = userAccountMapper.selectOne(new QueryWrapper<UserAccount>().eq("username", username));
        if (user == null || user.getStatus() != 1 || user.getDeleted() != 0) {
            throw new BusinessException(ErrorCode.TOKEN_INVALID, "用户状态异常");
        }

        // 原子比较并删除：并发/重放同一个 refresh token 时只有一个请求能成功，
        // 避免“双发都返回新 token”导致旧 token 仍然有效。
        if (!redisUtils.compareAndDelete(refreshKey, refreshToken)) {
            throw new BusinessException(ErrorCode.TOKEN_INVALID,
                    "refresh token 已被使用或并发刷新，请重新登录");
        }

        // 生成新的 access token 和 refresh token（轮换）
        String newAccessToken = jwtUtils.generateAccessToken(username);
        String newRefreshToken = jwtUtils.generateRefreshToken(username);

        // 更新 Redis 中的 refresh token
        redisUtils.set(refreshKey, newRefreshToken, REFRESH_TOKEN_TTL_SECONDS);

        return new LoginResponseDTO(newAccessToken, newRefreshToken, username,
                user.getMustChangePassword() != null && user.getMustChangePassword() == 1);
    }

    private String generateDeviceId(LoginContextDTO context) {
        String raw = context.getIp() + "|" + context.getDeviceCode();
        return sha256Hex(raw);
    }

    private boolean isLocked(String key, int threshold) {
        String raw = redisUtils.get(key);
        if (raw == null || raw.isBlank()) {
            return false;
        }
        try {
            return Integer.parseInt(raw.trim()) >= threshold;
        } catch (NumberFormatException ignored) {
            return false;
        }
    }

    private void incrementFailCount(String username, String ip) {
        String ipHash = sha256Hex(ip == null ? "" : ip).substring(0, 16);
        String failKey = LOGIN_FAIL_PREFIX + username + ":" + ipHash;
        String ipFailKey = LOGIN_FAIL_PREFIX + "ip:" + ipHash;
        Long failCount = redisUtils.increment(failKey);
        if (failCount != null && failCount == 1L) {
            redisUtils.expire(failKey, FAIL_WINDOW_SECONDS);
        }
        Long ipCount = redisUtils.increment(ipFailKey);
        if (ipCount != null && ipCount == 1L) {
            redisUtils.expire(ipFailKey, FAIL_WINDOW_SECONDS);
        }
        if (failCount != null && failCount >= MAX_FAIL_COUNT) {
            throw new BusinessException(ErrorCode.PASSWORD_ERROR, "失败次数过多，请稍后再试");
        }
        if (ipCount != null && ipCount >= MAX_IP_FAIL_COUNT) {
            throw new BusinessException(ErrorCode.PASSWORD_ERROR, "当前 IP 失败次数过多，请稍后再试");
        }
    }

    private String sha256Hex(String input) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] hash = digest.digest(input.getBytes(StandardCharsets.UTF_8));
            StringBuilder hexString = new StringBuilder();
            for (byte b : hash) {
                String hex = Integer.toHexString(0xff & b);
                if (hex.length() == 1) hexString.append('0');
                hexString.append(hex);
            }
            return hexString.toString();
        } catch (NoSuchAlgorithmException e) {
            return Integer.toHexString(input.hashCode());
        }
    }

    @Override
    public void logout(String token) {
        Claims claims = jwtUtils.parseToken(token);
        if (claims == null) {
            throw new BusinessException(ErrorCode.TOKEN_INVALID, "token无效");
        }
        String type = claims.get("type", String.class);
        if (!"access".equals(type)) {
            throw new BusinessException(ErrorCode.TOKEN_INVALID, "token类型错误");
        }

        String username = claims.getSubject();
        UserAccount user = userAccountMapper.selectOne(new QueryWrapper<UserAccount>().eq("username", username));
        if (user == null) {
            throw new BusinessException(ErrorCode.USER_NOT_FOUND, "用户不存在");
        }

        // 获取当前会话的设备ID
        String userSessionKey = SESSION_USER_PREFIX + user.getId();
        String deviceId = redisUtils.get(userSessionKey);
        if (deviceId != null && !deviceId.isEmpty()) {
            redisUtils.removeFromSet(SESSION_DEVICE_PREFIX + deviceId, String.valueOf(user.getId()));
        }

        // 清理会话和缓存
        redisUtils.delete(userSessionKey);
        redisUtils.delete(REFRESH_KEY_PREFIX + username);
        redisUtils.delete(PERM_CACHE_PREFIX + username);

        // access token 加入黑名单
        Date expiration = claims.getExpiration();
        long ttlSeconds = Math.max(0, (expiration.getTime() - System.currentTimeMillis()) / 1000);
        if (ttlSeconds > 0) {
            redisUtils.set(BLACKLIST_KEY_PREFIX + token, "logout", ttlSeconds);
        }
    }

    @Override
    public IPage<UserAccount> getUserPage(UserPageDTO dto) {
        Page<UserAccount> page = new Page<>(dto.getPageNum(), dto.getPageSize());
        QueryWrapper<UserAccount> wrapper = new QueryWrapper<>();
        if (dto.getUsername() != null && !dto.getUsername().isEmpty()) {
            wrapper.like("username", dto.getUsername());
        }
        if (dto.getStatus() != null) {
            wrapper.eq("status", dto.getStatus());
        }
        return userAccountMapper.selectPage(page, wrapper);
    }

    @Override
    public void updateUserStatus(UserStatusDTO dto) {
        UserAccount user = userAccountMapper.selectById(dto.getUserId());
        if (user == null) {
            throw new BusinessException(ErrorCode.USER_NOT_FOUND, "用户不存在");
        }
        user.setStatus(dto.getStatus());
        userAccountMapper.updateById(user);
        // 清除权限缓存
        redisUtils.delete(PERM_CACHE_PREFIX + user.getUsername());
        // 如果禁用用户，强制下线
        if (dto.getStatus() == 0) {
            forceLogout(user);
        }
    }

    @Override
    public void resetUserPassword(UserResetPasswordDTO dto) {
        UserAccount user = userAccountMapper.selectById(dto.getUserId());
        if (user == null) {
            throw new BusinessException(ErrorCode.USER_NOT_FOUND, "用户不存在");
        }
        user.setPassword(passwordEncoder.encode(dto.getNewPassword()));
        // 管理员重置密码后要求用户下次登录强制修改
        user.setMustChangePassword(1);
        userAccountMapper.updateById(user);
        // 强制下线（所有设备）
        forceLogout(user);
    }

    @Override
    public void deleteUser(Long userId) {
        UserAccount user = userAccountMapper.selectById(userId);
        // 用户不存在（含 id 无效/已被删除）时明确报错，避免"删除成功"的假象掩盖问题
        if (user == null) {
            throw new BusinessException(ErrorCode.USER_NOT_FOUND, "用户不存在或已被删除");
        }
        forceLogout(user);
        redisUtils.delete(PERM_CACHE_PREFIX + user.getUsername());
        int deleted = userAccountMapper.deleteById(userId);
        if (deleted <= 0) {
            throw new BusinessException(ErrorCode.USER_NOT_FOUND, "用户不存在或已被删除");
        }
    }

    /**
     * 强制用户下线（所有设备、所有token）
     */
    @Override
    public void forceLogoutById(Long userId) {
        UserAccount u = userAccountMapper.selectById(userId);
        if (u != null) forceLogout(u);
    }

    private void forceLogout(UserAccount user) {
        String username = user.getUsername();

        // 1. 清理 refresh token
        redisUtils.delete(REFRESH_KEY_PREFIX + username);

        // 2. 清理权限缓存
        redisUtils.delete(PERM_CACHE_PREFIX + username);

        // 3. 清理设备会话
        String userSessionKey = SESSION_USER_PREFIX + user.getId();
        String deviceId = redisUtils.get(userSessionKey);
        if (deviceId != null && !deviceId.isEmpty()) {
            redisUtils.removeFromSet(SESSION_DEVICE_PREFIX + deviceId, String.valueOf(user.getId()));
        }
        redisUtils.delete(userSessionKey);

        // 4. 存储撤销版本号，使所有旧的access token失效
        String revokeKey = REVOKE_KEY_PREFIX + user.getId();
        String revokeVersion = String.valueOf(System.currentTimeMillis());
        redisUtils.set(revokeKey, revokeVersion, 86400L); // 与 access token 24h 对齐，避免旧 token 复活
    }

    /** 按数据库列宽截断自由文本（IP/UA 均由客户端提供，长度不可信）。 */
    private static String truncate(String value, int max) {
        if (value == null) {
            return null;
        }
        return value.length() <= max ? value : value.substring(0, max);
    }
}