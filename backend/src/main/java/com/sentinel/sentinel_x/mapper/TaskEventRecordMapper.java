package com.sentinel.sentinel_x.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.sentinel.sentinel_x.entity.TaskEventRecord;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

@Mapper
public interface TaskEventRecordMapper extends BaseMapper<TaskEventRecord> {
    @Select("SELECT COALESCE(MAX(seq), 0) FROM task_event WHERE task_id = #{taskId}")
    long maxSeq(@Param("taskId") String taskId);
}
