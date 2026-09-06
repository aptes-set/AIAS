package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.UpdateWrapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.AssetGroupDTO;
import com.sentinel.sentinel_x.entity.Asset;
import com.sentinel.sentinel_x.entity.AssetGroup;
import com.sentinel.sentinel_x.mapper.AssetGroupMapper;
import com.sentinel.sentinel_x.mapper.AssetMapper;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

@Service
public class AssetGroupServiceImpl implements AssetGroupService {

    private final AssetGroupMapper assetGroupMapper;
    private final AssetMapper assetMapper;

    public AssetGroupServiceImpl(AssetGroupMapper assetGroupMapper, AssetMapper assetMapper) {
        this.assetGroupMapper = assetGroupMapper;
        this.assetMapper = assetMapper;
    }

    @Override
    public List<Map<String, Object>> listGroups(Long userId) {
        QueryWrapper<AssetGroup> wrapper = new QueryWrapper<>();
        wrapper.eq("user_id", userId).orderByAsc("create_time");
        List<AssetGroup> groups = assetGroupMapper.selectList(wrapper);

        List<Map<String, Object>> result = new ArrayList<>();
        for (AssetGroup group : groups) {
            Map<String, Object> item = new HashMap<>();
            item.put("id", group.getId());
            item.put("groupName", group.getGroupName());
            item.put("description", group.getDescription());
            item.put("createTime", group.getCreateTime());
            QueryWrapper<Asset> countWrapper = new QueryWrapper<>();
            countWrapper.eq("user_id", userId).eq("group_id", group.getId());
            item.put("assetCount", assetMapper.selectCount(countWrapper));
            result.add(item);
        }
        return result;
    }

    @Override
    public void addGroup(AssetGroupDTO dto, Long userId) {
        checkDuplicate(dto.getGroupName(), null, userId);
        AssetGroup group = new AssetGroup();
        group.setGroupName(dto.getGroupName());
        group.setDescription(dto.getDescription());
        group.setUserId(userId);
        group.setCreateTime(LocalDateTime.now());
        assetGroupMapper.insert(group);
    }

    @Override
    public void updateGroup(AssetGroupDTO dto, Long userId) {
        if (dto.getId() == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "分组ID不能为空");
        }
        AssetGroup group = assetGroupMapper.selectById(dto.getId());
        if (group == null || !group.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "分组不存在或无权限操作");
        }
        checkDuplicate(dto.getGroupName(), dto.getId(), userId);
        group.setGroupName(dto.getGroupName());
        group.setDescription(dto.getDescription());
        assetGroupMapper.updateById(group);
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public int deleteGroup(Long id, Long userId) {
        AssetGroup group = assetGroupMapper.selectById(id);
        if (group == null || !group.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "分组不存在或无权限操作");
        }
        // 组内资产保留，仅解除分组关联（移入"未分组"）
        UpdateWrapper<Asset> clearWrapper = new UpdateWrapper<>();
        clearWrapper.eq("user_id", userId).eq("group_id", id).set("group_id", null);
        int affected = assetMapper.update(null, clearWrapper);
        assetGroupMapper.deleteById(id);
        return affected;
    }

    private void checkDuplicate(String groupName, Long excludeId, Long userId) {
        QueryWrapper<AssetGroup> wrapper = new QueryWrapper<>();
        wrapper.eq("user_id", userId).eq("group_name", groupName);
        if (excludeId != null) {
            wrapper.ne("id", excludeId);
        }
        if (assetGroupMapper.selectCount(wrapper) > 0) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "分组名称已存在");
        }
    }
}
