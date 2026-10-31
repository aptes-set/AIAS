package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.EngagementDTO;
import com.sentinel.sentinel_x.entity.Engagement;
import com.sentinel.sentinel_x.mapper.EngagementMapper;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.net.URI;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * 交战服务实现（P1）。
 *
 * <p>设计要点：</p>
 * <ul>
 *   <li>所有查询都带 {@code user_id} 条件，越权读不到别人的交战；</li>
 *   <li>{@code closed} 之后只读（规格书：关闭后不允许改）；</li>
 *   <li>{@link #isTargetAllowed} 是范围强制的入口，供内核 ScopePolicy 调用。</li>
 * </ul>
 */
@Service
public class EngagementServiceImpl implements EngagementService {

    static final Set<String> RISK_PROFILES = Set.of("standard", "deep", "aggressive", "custom");
    static final Set<String> STATUSES = Set.of("draft", "active", "paused", "closed");

    private final EngagementMapper engagementMapper;

    public EngagementServiceImpl(EngagementMapper engagementMapper) {
        this.engagementMapper = engagementMapper;
    }

    @Override
    public IPage<Engagement> page(Long userId, int pageNum, int pageSize, String status) {
        Page<Engagement> page = new Page<>(Math.max(1, pageNum), Math.min(Math.max(1, pageSize), 100));
        QueryWrapper<Engagement> wrapper = new QueryWrapper<>();
        wrapper.eq("user_id", userId);
        if (status != null && !status.isBlank()) {
            wrapper.eq("status", status);
        }
        wrapper.orderByDesc("create_time");
        return engagementMapper.selectPage(page, wrapper);
    }

    @Override
    public List<Engagement> listMine(Long userId) {
        return engagementMapper.selectList(
                new QueryWrapper<Engagement>().eq("user_id", userId).orderByDesc("create_time"));
    }

    @Override
    @Transactional
    public Engagement create(EngagementDTO dto, Long userId) {
        validate(dto);
        // 审计修复：创建时不允许直接 closed —— 否则可以绕过 close 的权限与语义
        String status = dto.getStatus() == null || dto.getStatus().isBlank() ? "draft" : dto.getStatus();
        if ("closed".equals(status)) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "新建交战不能直接是 closed，请用关闭接口");
        }
        Engagement entity = new Engagement();
        entity.setUserId(userId);
        apply(dto, entity);
        entity.setStatus(status);
        validateActive(entity);
        engagementMapper.insert(entity);
        return entity;
    }

    @Override
    public Engagement get(Long id, Long userId) {
        Engagement entity = engagementMapper.selectById(id);
        if (entity == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "交战不存在");
        }
        if (!entity.getUserId().equals(userId)) {
            // 不暴露"存在但不属于你"，统一按无权限处理
            throw new BusinessException(ErrorCode.NO_PERMISSION, "无权访问该交战");
        }
        return entity;
    }

    @Override
    @Transactional
    public Engagement update(EngagementDTO dto, Long userId) {
        if (dto.getId() == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "id 不能为空");
        }
        Engagement entity = get(dto.getId(), userId);
        if ("closed".equals(entity.getStatus())) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "交战已关闭，不允许修改");
        }
        validate(dto);
        // 审计修复：状态迁移只能走 close()（它有自己的权限码 engagement:close）。
        // 否则只有 engagement:edit 的人也能"关闭"交战，绕过权限边界。
        if ("closed".equals(dto.getStatus())) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "关闭交战请使用 /close 接口");
        }
        apply(dto, entity);
        if (dto.getStatus() != null && !dto.getStatus().isBlank()) {
            entity.setStatus(dto.getStatus());
        }
        validateActive(entity);
        engagementMapper.updateById(entity);
        return entity;
    }

    @Override
    @Transactional
    public Engagement close(Long id, Long userId) {
        Engagement entity = get(id, userId);
        if ("closed".equals(entity.getStatus())) {
            return entity; // 幂等
        }
        entity.setStatus("closed");
        engagementMapper.updateById(entity);
        return entity;
    }

    @Override
    public boolean isTargetAllowed(Long engagementId, Long userId, String target) {
        if (engagementId == null || target == null || target.isBlank()) {
            return true; // 没有交战约束：交由上层（旧行为保持不变）
        }
        Engagement entity = engagementMapper.selectById(engagementId);
        if (entity == null || !entity.getUserId().equals(userId)) {
            return false;
        }
        if (!"active".equals(entity.getStatus())) {
            return false; // 只有 active 的交战允许执行
        }
        // P1 欠账：active 交战必须有授权书编号与时间窗口；窗口外一律拒绝
        if (entity.getAuthorizationRef() == null || entity.getAuthorizationRef().isBlank()) {
            return false;
        }
        LocalDateTime now = LocalDateTime.now();
        if (entity.getWindowStart() == null || entity.getWindowEnd() == null) {
            return false;
        }
        if (now.isBefore(entity.getWindowStart()) || now.isAfter(entity.getWindowEnd())) {
            return false;
        }
        String host = hostOf(target);
        if (host == null) {
            return false;
        }
        if (containsHost(entity.getExclusions(), host)) {
            return false;
        }
        List<Map<String, Object>> targets = asList(entity.getTargets());
        if (targets.isEmpty()) {
            return true; // 未限制范围
        }
        return containsHost(targets, host);
    }

    // ---------------------------------------------------------------- 内部

    private void validate(EngagementDTO dto) {
        String risk = dto.getRiskProfile();
        if (risk != null && !risk.isBlank() && !RISK_PROFILES.contains(risk)) {
            throw new BusinessException(ErrorCode.PARAM_ERROR,
                    "riskProfile 只能是 " + String.join("/", RISK_PROFILES));
        }
        String status = dto.getStatus();
        if (status != null && !status.isBlank() && !STATUSES.contains(status)) {
            throw new BusinessException(ErrorCode.PARAM_ERROR,
                    "status 只能是 " + String.join("/", STATUSES));
        }
        if (dto.getWindowStart() != null && dto.getWindowEnd() != null
                && dto.getWindowEnd().isBefore(dto.getWindowStart())) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "结束时间不能早于开始时间");
        }
    }

    /** active 交战必须有授权书编号与完整时间窗口（P1 欠账收口，fail-closed）。 */
    private void validateActive(Engagement entity) {
        if (!"active".equals(entity.getStatus())) {
            return;
        }
        if (entity.getAuthorizationRef() == null || entity.getAuthorizationRef().isBlank()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "激活交战必须填写授权书编号 authorizationRef");
        }
        if (entity.getWindowStart() == null || entity.getWindowEnd() == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "激活交战必须填写时间窗口 windowStart/windowEnd");
        }
    }

    private void apply(EngagementDTO dto, Engagement entity) {
        entity.setName(dto.getName().trim());
        entity.setAuthorizationRef(dto.getAuthorizationRef());
        entity.setRoe(dto.getRoe());
        entity.setTargets(dto.getTargets());
        entity.setExclusions(dto.getExclusions());
        entity.setWindowStart(dto.getWindowStart());
        entity.setWindowEnd(dto.getWindowEnd());
        entity.setRiskProfile(dto.getRiskProfile() == null || dto.getRiskProfile().isBlank()
                ? "standard" : dto.getRiskProfile());
        entity.setDataPolicy(dto.getDataPolicy());
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> asList(Object raw) {
        if (raw instanceof List<?> list) {
            return (List<Map<String, Object>>) list;
        }
        return List.of();
    }

    /** 从 URL/IP/域名里取主机名：去协议、去端口、去路径、小写。 */
    static String hostOf(String target) {
        if (target == null || target.isBlank()) {
            return null;
        }
        String value = target.trim();
        try {
            if (value.contains("://")) {
                return URI.create(value).getHost() == null
                        ? null : URI.create(value).getHost().toLowerCase(Locale.ROOT);
            }
        } catch (IllegalArgumentException ignored) {
            // 落到手工解析
        }
        String host = value.split("/")[0];
        int colon = host.indexOf(':');
        if (colon > 0) {
            host = host.substring(0, colon);
        }
        host = host.toLowerCase(Locale.ROOT);
        return host.isEmpty() ? null : host;
    }

    private static boolean containsHost(Object raw, String host) {
        for (Map<String, Object> item : asList(raw)) {
            String value = item.get("value") == null ? null : String.valueOf(item.get("value"));
            String candidate = hostOf(value);
            if (candidate == null) {
                continue;
            }
            // 支持 "排除整个域"：app.example.com 命中 example.com 的排除项
            if (host.equals(candidate) || host.endsWith("." + candidate)) {
                return true;
            }
        }
        return false;
    }

    /** 供其它服务判断：某个任务是否还能写入（交战已关闭时只读）。 */
    public boolean isWritable(Engagement entity) {
        return entity != null && !"closed".equals(entity.getStatus());
    }

    LocalDateTime now() {
        return LocalDateTime.now();
    }
}
