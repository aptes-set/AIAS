package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.dto.FindingCreateDTO;
import com.sentinel.sentinel_x.dto.FindingPatchDTO;
import com.sentinel.sentinel_x.dto.FindingTransitionDTO;
import com.sentinel.sentinel_x.entity.Finding;

import java.util.List;

public interface FindingService {

    Finding create(Long taskId, Long userId, FindingCreateDTO dto);

    Finding get(Long taskId, Long id);

    /** 用户维度的读取（userId 非空时强制 user_id 过滤，修复跨租户 IDOR）。 */
    Finding get(Long taskId, Long id, Long userId);

    Finding getByFingerprint(Long taskId, String fingerprint);

    List<Finding> list(Long taskId, String severity, String status, String vulnType);

    List<Finding> list(Long taskId, Long userId, String severity, String status, String vulnType);

    /** 数据库分页，避免前端一次拉取全部 finding。 */
    IPage<Finding> page(Long taskId, Long userId, int pageNum, int pageSize,
                        String severity, String status, String vulnType);

    Finding patch(Long taskId, Long id, FindingPatchDTO dto);

    Finding patch(Long taskId, Long id, FindingPatchDTO dto, Long userId);

    Finding transition(Long taskId, Long id, FindingTransitionDTO dto);

    Finding transition(Long taskId, Long id, FindingTransitionDTO dto, Long userId);
}