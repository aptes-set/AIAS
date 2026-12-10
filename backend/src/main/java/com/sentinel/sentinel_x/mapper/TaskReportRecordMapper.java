package com.sentinel.sentinel_x.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.sentinel.sentinel_x.dto.TaskReportFeedItem;
import com.sentinel.sentinel_x.entity.TaskReportRecord;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

import java.util.List;

/**
 * task_report 的数据访问。
 *
 * <p>B1 新增两条 {@code @Select}（**不建视图、不加表/列**）：
 * 列表 feed 与总数。两条都按 {@code task.user_id = 当前用户} 过滤——
 * 跨用户查询天然返回空结果（不返回 403，避免用状态码枚举他人报告是否存在）。</p>
 */
@Mapper
public interface TaskReportRecordMapper extends BaseMapper<TaskReportRecord> {

    String FEED_WHERE = """
            FROM task_report r
            JOIN task t ON t.id = r.task_id
            WHERE t.user_id = #{userId}
              AND (#{keyword} IS NULL OR #{keyword} = ''
                   OR r.kind LIKE CONCAT('%', #{keyword}, '%')
                   OR t.target_url LIKE CONCAT('%', #{keyword}, '%'))
            """;

    @Select("""
            SELECT r.id AS reportId,
                   r.task_id AS taskId,
                   r.kind AS kind,
                   r.created_at AS createdAt,
                   r.final_reason AS finalReason,
                   t.target_url AS targetUrl
            """ + FEED_WHERE + """
            ORDER BY r.created_at DESC
            LIMIT #{offset}, #{size}
            """)
    List<TaskReportFeedItem> selectFeed(@Param("userId") Long userId,
                                        @Param("keyword") String keyword,
                                        @Param("offset") int offset,
                                        @Param("size") int size);

    @Select("SELECT COUNT(*) " + FEED_WHERE)
    long countFeed(@Param("userId") Long userId, @Param("keyword") String keyword);

    /** 按 id 取报告，同时校验任务归属；不属于当前用户时返回 null（对外统一 404）。 */
    @Select("""
            SELECT r.*
            FROM task_report r
            JOIN task t ON t.id = r.task_id
            WHERE r.id = #{reportId} AND t.user_id = #{userId}
            """)
    TaskReportRecord selectOwned(@Param("reportId") String reportId,
                                 @Param("userId") Long userId);
}
