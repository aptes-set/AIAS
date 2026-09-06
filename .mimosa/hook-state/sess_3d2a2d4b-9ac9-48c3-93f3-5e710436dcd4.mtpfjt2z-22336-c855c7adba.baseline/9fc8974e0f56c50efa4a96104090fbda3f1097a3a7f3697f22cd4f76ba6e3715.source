package com.sentinel.sentinel_x.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.sentinel.sentinel_x.entity.Vulnerability;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

import java.util.List;
import java.util.Map;

@Mapper
public interface VulnerabilityMapper extends BaseMapper<Vulnerability> {

    /**
     * 按等级统计当前用户的漏洞数量
     */
    @Select("SELECT level, COUNT(*) AS count FROM vulnerability " +
            "WHERE user_id = #{userId} GROUP BY level")
    List<Map<String, Object>> countByLevelGroup(@Param("userId") Long userId);
}