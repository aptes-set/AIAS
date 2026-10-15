package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.entity.AiModel;
import com.sentinel.sentinel_x.mapper.AiModelMapper;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.util.List;

/**
 * AI 模型目录实现：管理端变更直接落库，前端列表实时生效。
 * 已移除积分单价相关逻辑（BYOK 模式下用户自行承担费用）。
 */
@Slf4j
@Service
public class AiModelServiceImpl implements AiModelService {

    private final AiModelMapper mapper;

    public AiModelServiceImpl(AiModelMapper mapper) {
        this.mapper = mapper;
    }

    @Override
    public List<AiModel> listEnabled() {
        return mapper.selectList(new LambdaQueryWrapper<AiModel>()
                .eq(AiModel::getStatus, AiModel.STATUS_ENABLED)
                .orderByAsc(AiModel::getProvider)
                .orderByAsc(AiModel::getModel));
    }

    @Override
    public List<AiModel> listAll() {
        return mapper.selectList(new LambdaQueryWrapper<AiModel>()
                .orderByAsc(AiModel::getProvider)
                .orderByAsc(AiModel::getModel));
    }

    @Override
    public AiModel getByModel(String model) {
        if (model == null || model.isBlank()) return null;
        return mapper.selectOne(new LambdaQueryWrapper<AiModel>()
                .eq(AiModel::getModel, model));
    }

    @Override
    public AiModel create(AiModel model) {
        if (getByModel(model.getModel()) != null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "模型标识已存在: " + model.getModel());
        }
        if (model.getStatus() == null || model.getStatus().isBlank()) {
            model.setStatus(AiModel.STATUS_ENABLED);
        }
        mapper.insert(model);
        return model;
    }

    @Override
    public AiModel update(Long id, AiModel patch) {
        AiModel existing = mapper.selectById(id);
        if (existing == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "模型不存在");
        }
        if (patch.getDisplayName() != null) existing.setDisplayName(patch.getDisplayName());
        if (patch.getStatus() != null) existing.setStatus(patch.getStatus());
        if (patch.getDescription() != null) existing.setDescription(patch.getDescription());
        if (patch.getProvider() != null && !patch.getProvider().isBlank()) {
            existing.setProvider(patch.getProvider());
        }
        mapper.updateById(existing);
        return existing;
    }

    @Override
    public void delete(Long id) {
        if (mapper.selectById(id) == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "模型不存在");
        }
        mapper.deleteById(id);
    }
}
