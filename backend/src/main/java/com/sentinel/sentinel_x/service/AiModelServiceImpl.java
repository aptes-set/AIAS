package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.entity.AiModel;
import com.sentinel.sentinel_x.mapper.AiModelMapper;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.util.List;

/**
 * AI 模型目录实现：单价解析带兜底（未知模型按 DEFAULT_FALLBACK_PRICE 计费，
 * 防止目录漏配导致免费调用）；管理端变更直接落库，前端列表实时生效。
 */
@Slf4j
@Service
public class AiModelServiceImpl implements AiModelService {

    /** 未知/漏配模型的兜底单价（积分/千 token） */
    private static final BigDecimal DEFAULT_FALLBACK_PRICE = BigDecimal.ONE;

    private final AiModelMapper mapper;

    public AiModelServiceImpl(AiModelMapper mapper) {
        this.mapper = mapper;
    }

    @Override
    public List<AiModel> listEnabled() {
        return mapper.selectList(new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<AiModel>()
                .eq(AiModel::getStatus, AiModel.STATUS_ENABLED)
                .orderByAsc(AiModel::getPrice));
    }

    @Override
    public List<AiModel> listAll() {
        return mapper.selectList(new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<AiModel>()
                .orderByAsc(AiModel::getProvider));
    }

    @Override
    public AiModel getByModel(String model) {
        if (model == null || model.isBlank()) {
            return null;
        }
        return mapper.selectOne(new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<AiModel>()
                .eq(AiModel::getModel, model));
    }

    @Override
    public BigDecimal resolvePrice(String model) {
        AiModel aiModel = getByModel(model);
        if (aiModel == null || !AiModel.STATUS_ENABLED.equals(aiModel.getStatus())
                || aiModel.getPrice() == null) {
            log.warn("模型目录未命中或未启用（{}），按兜底单价计费", model);
            return DEFAULT_FALLBACK_PRICE;
        }
        return aiModel.getPrice();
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
            throw new BusinessException(ErrorCode.AI_MODEL_NOT_FOUND, "模型不存在");
        }
        if (patch.getDisplayName() != null) {
            existing.setDisplayName(patch.getDisplayName());
        }
        if (patch.getPrice() != null) {
            existing.setPrice(patch.getPrice());
        }
        if (patch.getStatus() != null) {
            existing.setStatus(patch.getStatus());
        }
        if (patch.getDescription() != null) {
            existing.setDescription(patch.getDescription());
        }
        if (patch.getProvider() != null && !patch.getProvider().isBlank()) {
            existing.setProvider(patch.getProvider());
        }
        mapper.updateById(existing);
        return existing;
    }

    @Override
    public void delete(Long id) {
        if (mapper.selectById(id) == null) {
            throw new BusinessException(ErrorCode.AI_MODEL_NOT_FOUND, "模型不存在");
        }
        mapper.deleteById(id);
    }
}
