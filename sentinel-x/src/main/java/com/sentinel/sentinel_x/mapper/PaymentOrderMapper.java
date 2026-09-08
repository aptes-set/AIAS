package com.sentinel.sentinel_x.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.sentinel.sentinel_x.entity.PaymentOrder;
import org.apache.ibatis.annotations.Mapper;

/** 充值订单 Mapper（MyBatis-Plus，全部查询走条件构造器参数绑定） */
@Mapper
public interface PaymentOrderMapper extends BaseMapper<PaymentOrder> {
}
