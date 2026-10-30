package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.dto.EngagementDTO;
import com.sentinel.sentinel_x.entity.Engagement;

import java.util.List;

/**
 * 交战（授权边界）服务（P1）。
 */
public interface EngagementService {

    /** 分页查询当前用户的交战；status 可空 */
    IPage<Engagement> page(Long userId, int pageNum, int pageSize, String status);

    /** 当前用户的全部交战（下拉框用） */
    List<Engagement> listMine(Long userId);

    Engagement create(EngagementDTO dto, Long userId);

    Engagement get(Long id, Long userId);

    Engagement update(EngagementDTO dto, Long userId);

    /** 关闭交战：closed 后只读，不允许再改 */
    Engagement close(Long id, Long userId);

    /**
     * 目标是否在交战范围内且未被排除（P1 的范围强制入口）。
     *
     * @return true 表示允许
     */
    boolean isTargetAllowed(Long engagementId, Long userId, String target);
}
