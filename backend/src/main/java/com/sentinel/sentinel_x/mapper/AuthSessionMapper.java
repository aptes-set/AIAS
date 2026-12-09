package com.sentinel.sentinel_x.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.sentinel.sentinel_x.entity.AuthSession;
import org.apache.ibatis.annotations.Mapper;

/** P7-1：auth_session 表访问（无自定义 SQL，查询条件在 service 里用 QueryWrapper 表达）。 */
@Mapper
public interface AuthSessionMapper extends BaseMapper<AuthSession> {
}
