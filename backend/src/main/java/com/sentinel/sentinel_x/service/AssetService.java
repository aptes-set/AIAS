package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.dto.AssetDTO;
import com.sentinel.sentinel_x.dto.AssetImportDTO;
import com.sentinel.sentinel_x.dto.AssetQueryDTO;
import com.sentinel.sentinel_x.entity.Asset;

import java.util.List;

public interface AssetService {
    IPage<Asset> getAssetPage(AssetQueryDTO dto, Long userId);
    void addAsset(AssetDTO dto, Long userId);
    void updateAsset(AssetDTO dto, Long userId);
    void deleteAsset(Long id, Long userId);
    /**
     * 批量删除资产（校验归属权），返回实际删除数量
     */
    int deleteAssets(List<Long> ids, Long userId);
    /**
     * 批量修改资产分组：校验分组与资产均归属当前用户后批量更新，返回实际更新数量
     */
    int batchUpdateGroup(List<Long> assetIds, Long groupId, Long userId);
    /**
     * 目标是否登记在当前用户资产台账中（按 host 归一化比较）。
     * 用于 AI 渗透入口的归属校验，防止任意用户驱动平台打第三方主机。
     */
    boolean isTargetOwned(Long userId, String target);
    /**
     * 批量导入资产，返回新增数量
     */
    int importAssets(AssetImportDTO dto, Long userId);
}