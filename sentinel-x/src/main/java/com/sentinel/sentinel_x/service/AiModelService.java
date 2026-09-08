package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.entity.AiModel;

import java.math.BigDecimal;
import java.util.List;

/** AI 模型目录服务（商业化）：模型列表 / 单价查询 / 管理端维护 */
public interface AiModelService {

    /** 前端可选模型（status=enabled） */
    List<AiModel> listEnabled();

    /** 管理端全量列表 */
    List<AiModel> listAll();

    /** 按模型标识查询（不存在返回 null） */
    AiModel getByModel(String model);

    /** 按模型标识取计费单价；模型不存在或停用返回默认单价（兜底 1 积分/千token） */
    BigDecimal resolvePrice(String model);

    /** 新增模型（管理端） */
    AiModel create(AiModel model);

    /** 更新模型（管理端，含调价/启停） */
    AiModel update(Long id, AiModel patch);

    /** 删除模型（管理端） */
    void delete(Long id);
}
