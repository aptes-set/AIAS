package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.UpdateWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.AssetDTO;
import com.sentinel.sentinel_x.dto.AssetImportDTO;
import com.sentinel.sentinel_x.dto.AssetQueryDTO;
import com.sentinel.sentinel_x.entity.Asset;
import com.sentinel.sentinel_x.entity.AssetGroup;
import com.sentinel.sentinel_x.mapper.AssetGroupMapper;
import com.sentinel.sentinel_x.mapper.AssetMapper;
import com.sentinel.sentinel_x.service.AssetService;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.List;

@Service
public class AssetServiceImpl implements AssetService {

    private final AssetMapper assetMapper;
    private final AssetGroupMapper assetGroupMapper;

    public AssetServiceImpl(AssetMapper assetMapper, AssetGroupMapper assetGroupMapper) {
        this.assetMapper = assetMapper;
        this.assetGroupMapper = assetGroupMapper;
    }

    @Override
    public IPage<Asset> getAssetPage(AssetQueryDTO dto, Long userId) {
        Page<Asset> page = new Page<>(dto.getPageNum(), dto.getPageSize());
        QueryWrapper<Asset> wrapper = new QueryWrapper<>();
        // 数据权限：只查询当前用户的资产
        wrapper.eq("user_id", userId);
        if (dto.getKeyword() != null && !dto.getKeyword().isEmpty()) {
            wrapper.and(w -> w.like("asset_name", dto.getKeyword())
                    .or().like("target", dto.getKeyword()));
        }
        if (dto.getGroupId() != null) {
            wrapper.eq("group_id", dto.getGroupId());
        }
        wrapper.orderByDesc("create_time");
        return assetMapper.selectPage(page, wrapper);
    }

    @Override
    public boolean isTargetOwned(Long userId, String target) {
        String host = hostOf(target);
        if (host == null || userId == null) {
            return false;
        }
        List<Asset> assets = assetMapper.selectList(
                new QueryWrapper<Asset>().eq("user_id", userId));
        for (Asset asset : assets) {
            if (host.equals(hostOf(asset.getTarget()))) {
                return true;
            }
        }
        return false;
    }

    private static String hostOf(String raw) {
        if (raw == null || raw.isBlank()) {
            return null;
        }
        try {
            String s = raw.trim();
            if (!s.contains("://")) {
                s = "http://" + s;
            }
            java.net.URI uri = new java.net.URI(s);
            String host = uri.getHost();
            return host == null ? null : host.toLowerCase(java.util.Locale.ROOT);
        } catch (Exception e) {
            return null;
        }
    }

    @Override
    public void addAsset(AssetDTO dto, Long userId) {
        Asset asset = new Asset();
        asset.setAssetName(dto.getAssetName());
        asset.setTarget(dto.getTarget());
        asset.setAssetType(dto.getAssetType());
        asset.setGroupId(dto.getGroupId());
        asset.setOwner(dto.getOwner());
        asset.setStatus(dto.getStatus());
        asset.setUserId(userId);
        asset.setCreateTime(LocalDateTime.now());
        assetMapper.insert(asset);
    }

    @Override
    public void updateAsset(AssetDTO dto, Long userId) {
        Asset asset = assetMapper.selectById(dto.getId());
        if (asset == null || !asset.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "资产不存在或无权限操作");
        }
        asset.setAssetName(dto.getAssetName());
        asset.setTarget(dto.getTarget());
        asset.setAssetType(dto.getAssetType());
        asset.setGroupId(dto.getGroupId());
        asset.setOwner(dto.getOwner());
        asset.setStatus(dto.getStatus());
        asset.setUpdateTime(LocalDateTime.now());
        assetMapper.updateById(asset);
    }

    @Override
    public void deleteAsset(Long id, Long userId) {
        Asset asset = assetMapper.selectById(id);
        if (asset == null || !asset.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "资产不存在或无权限操作");
        }
        assetMapper.deleteById(id);
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public int deleteAssets(List<Long> ids, Long userId) {
        if (ids == null || ids.isEmpty()) {
            return 0;
        }
        // 一次查询确认归属 + 一次批量删除（原实现 3N 次往返）
        QueryWrapper<Asset> ownedQuery = new QueryWrapper<>();
        ownedQuery.in("id", ids).eq("user_id", userId).select("id");
        List<Asset> owned = assetMapper.selectList(ownedQuery);
        if (owned.isEmpty()) {
            return 0;
        }
        List<Long> ownedIds = owned.stream().map(Asset::getId).toList();
        QueryWrapper<Asset> deleteQuery = new QueryWrapper<>();
        deleteQuery.in("id", ownedIds).eq("user_id", userId);
        return assetMapper.delete(deleteQuery);
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public int batchUpdateGroup(List<Long> assetIds, Long groupId, Long userId) {
        if (assetIds == null || assetIds.isEmpty()) {
            return 0;
        }
        if (groupId != null) {
            // 分组归属校验：不允许把资产移动到他人分组
            AssetGroup group = assetGroupMapper.selectById(groupId);
            if (group == null || !group.getUserId().equals(userId)) {
                throw new BusinessException(ErrorCode.NO_PERMISSION, "分组不存在或无权限操作");
            }
        }
        // 只更新当前用户名下的资产；groupId 为 null 表示移出分组
        UpdateWrapper<Asset> wrapper = new UpdateWrapper<>();
        wrapper.in("id", assetIds)
                .eq("user_id", userId)
                .set("group_id", groupId)
                .set("update_time", LocalDateTime.now());
        return assetMapper.update(null, wrapper);
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public int importAssets(AssetImportDTO dto, Long userId) {
        int successCount = 0;
        for (AssetImportDTO.AssetItem item : dto.getAssets()) {
            if (item.getTarget() == null || item.getTarget().isBlank()) {
                continue;
            }
            // 去重：同一用户下 target 已存在则跳过
            QueryWrapper<Asset> wrapper = new QueryWrapper<>();
            wrapper.eq("user_id", userId).eq("target", item.getTarget());
            if (assetMapper.selectCount(wrapper) > 0) {
                continue;
            }

            Asset asset = new Asset();
            asset.setAssetName(item.getAssetName());
            asset.setTarget(item.getTarget());
            String assetType = item.getAssetType();
            if (assetType == null || assetType.isBlank()) {
                assetType = detectAssetType(item.getTarget());
            }
            asset.setAssetType(assetType);
            asset.setStatus(1);
            asset.setUserId(userId);
            asset.setCreateTime(LocalDateTime.now());
            asset.setUpdateTime(LocalDateTime.now());
            assetMapper.insert(asset);
            successCount++;
        }
        return successCount;
    }
    private String detectAssetType(String target) {
        if (target == null || target.isBlank()) return "DOMAIN";
        if (target.startsWith("http://") || target.startsWith("https://")) return "URL";
        // 简单判断 IP：纯数字点分或含冒号
        if (target.matches("\\d{1,3}(\\.\\d{1,3}){3}") || target.contains(":")) {
            return "IP";
        }
        return "DOMAIN";
    }
}