package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.dto.AssetGroupDTO;
import com.sentinel.sentinel_x.entity.AssetGroup;

import java.util.List;
import java.util.Map;

public interface AssetGroupService {

    /** 查询当前用户的全部分组（含每组资产数量） */
    List<Map<String, Object>> listGroups(Long userId);

    /** 新增分组，同一用户下分组名唯一 */
    void addGroup(AssetGroupDTO dto, Long userId);

    /** 修改分组 */
    void updateGroup(AssetGroupDTO dto, Long userId);

    /**
     * 删除分组；组内资产不删除，仅将其 group_id 置空（移入未分组）。
     * 返回被移出分组的资产数量。
     */
    int deleteGroup(Long id, Long userId);
}
