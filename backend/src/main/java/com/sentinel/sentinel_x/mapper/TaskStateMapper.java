package com.sentinel.sentinel_x.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.sentinel.sentinel_x.entity.TaskState;
import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Update;

import java.time.LocalDateTime;

/**
 * {@code task_state} 仓储。除 BaseMapper 的读写外，只有两处状态机专用 SQL：
 *
 * <ul>
 *   <li>{@link #casUpdate}：{@code WHERE task_id=? AND version=?} 的乐观锁更新，
 *       命中返回 1、版本过期返回 0；</li>
 *   <li>{@link #insertWaitingIfAbsent}：幂等建初始行（WAITING / version=0），
 *       并发重复调用由主键吞掉（INSERT IGNORE），不报错也不覆盖已有行。</li>
 * </ul>
 */
public interface TaskStateMapper extends BaseMapper<TaskState> {

    /**
     * 条件更新：只有当前版本等于 {@code expectVersion} 时才把 state 改成新值并把 version +1。
     *
     * @return 受影响行数（1 = 抢到，0 = 版本过期/行不存在）
     */
    @Update("UPDATE task_state SET state = #{state}, version = version + 1, "
            + "updated_at = #{updatedAt} "
            + "WHERE task_id = #{taskId} AND version = #{expectVersion}")
    int casUpdate(@Param("taskId") String taskId,
                  @Param("state") String state,
                  @Param("expectVersion") long expectVersion,
                  @Param("updatedAt") LocalDateTime updatedAt);

    /**
     * 幂等建初始行：已存在则不做任何事。
     *
     * @return 1 = 新插入，0 = 已存在
     */
    @Insert("INSERT IGNORE INTO task_state(task_id, state, version, updated_at) "
            + "VALUES (#{taskId}, 'WAITING', 0, #{updatedAt})")
    int insertWaitingIfAbsent(@Param("taskId") String taskId,
                              @Param("updatedAt") LocalDateTime updatedAt);
}
