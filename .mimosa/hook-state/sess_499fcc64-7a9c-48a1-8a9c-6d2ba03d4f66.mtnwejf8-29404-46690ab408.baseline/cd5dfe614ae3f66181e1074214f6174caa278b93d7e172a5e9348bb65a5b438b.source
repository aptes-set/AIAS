package com.sentinel.sentinel_x.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.sentinel.sentinel_x.entity.OperationLog;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;

import java.util.List;
import java.util.Map;

@Mapper
public interface OperationLogMapper extends BaseMapper<OperationLog> {

    /**
     * 统计最近 N 天登录趋势
     * 返回字段：date（yyyy-MM-dd），count（登录次数）
     */
    @Select("SELECT DATE_FORMAT(create_time, '%Y-%m-%d') AS date, COUNT(*) AS count " +
            "FROM operation_log " +
            "WHERE operation = '用户登录' AND create_time >= DATE_SUB(CURDATE(), INTERVAL #{days} DAY) " +
            "GROUP BY DATE_FORMAT(create_time, '%Y-%m-%d') " +
            "ORDER BY date ASC")
    List<Map<String, Object>> countLoginTrendByDays(int days);
}