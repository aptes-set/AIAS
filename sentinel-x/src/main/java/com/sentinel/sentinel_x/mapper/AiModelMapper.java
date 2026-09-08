package com.sentinel.sentinel_x.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.sentinel.sentinel_x.entity.AiModel;
import org.apache.ibatis.annotations.Mapper;

/** AI 模型目录 Mapper（MyBatis-Plus，全部查询走条件构造器参数绑定） */
@Mapper
public interface AiModelMapper extends BaseMapper<AiModel> {
}
