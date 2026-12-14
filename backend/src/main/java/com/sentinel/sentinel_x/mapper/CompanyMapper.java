package com.sentinel.sentinel_x.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.sentinel.sentinel_x.entity.Company;
import org.apache.ibatis.annotations.Mapper;

/** 公司表 Mapper（MyBatis-Plus，无 XML）。 */
@Mapper
public interface CompanyMapper extends BaseMapper<Company> {
}
