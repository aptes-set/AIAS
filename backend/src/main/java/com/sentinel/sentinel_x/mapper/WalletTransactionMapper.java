package com.sentinel.sentinel_x.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.sentinel.sentinel_x.entity.WalletTransaction;
import org.apache.ibatis.annotations.Mapper;

/** 钱包流水 Mapper（MyBatis-Plus，全部查询走条件构造器参数绑定） */
@Mapper
public interface WalletTransactionMapper extends BaseMapper<WalletTransaction> {
}
