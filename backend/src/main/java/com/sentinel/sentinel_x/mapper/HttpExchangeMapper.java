package com.sentinel.sentinel_x.mapper;

import com.baomidou.mybatisplus.core.conditions.Wrapper;
import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.core.toolkit.Constants;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.entity.HttpExchange;
import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Options;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

/**
 * http_exchange（v1）与 http_exchange_v2 的访问入口。
 *
 * <p>Phase 5.4（2026-12-11）：迁移期间两条写路径并存 —— {@code save()} 在
 * {@code HTTP_EXCHANGE_DUAL_WRITE=1} 时同时写 v1 和 v2；{@code HTTP_EXCHANGE_READ_V2=1}
 * 时读路径走 v2。v2 表是 v1 的克隆（V35），字段一一对应，所以这里只加 SQL，不加实体。</p>
 */
@Mapper
public interface HttpExchangeMapper extends BaseMapper<HttpExchange> {

    /**
     * 双写：把同一行原样写进 v2，**主键沿用 v1 的 id**。
     *
     * <p>为什么必须同 id：读路径切 v2 之后 {@code GET /http-exchange/{id}} 用的还是 v1 时代的
     * id，两条表各跑各的 AUTO_INCREMENT 会让同一个 id 指向不同行 —— 那就不叫迁移成功了。
     * v2 的存量是 V35 原样搬过来的（id 一致），所以继续沿用 id 就能保持全表逐行对齐。</p>
     */
    @Insert("INSERT INTO http_exchange_v2 "
            + "(id, task_id, user_id, session_id, label, method, url, request_headers, request_cookies, "
            + " request_body, response_status, response_headers, response_body, body_hash, elapsed_ms, "
            + " error, tls_info, artifact_path, console_log, tags, source, body_truncated, "
            + " body_omitted, create_time) VALUES "
            + "(#{e.id}, #{e.taskId}, #{e.userId}, #{e.sessionId}, #{e.label}, #{e.method}, #{e.url}, "
            + " #{e.requestHeaders}, #{e.requestCookies}, #{e.requestBody}, #{e.responseStatus}, "
            + " #{e.responseHeaders}, #{e.responseBody}, #{e.bodyHash}, #{e.elapsedMs}, #{e.error}, "
            + " #{e.tlsInfo}, #{e.artifactPath}, #{e.consoleLog}, #{e.tags}, #{e.source}, "
            + " #{e.bodyTruncated}, #{e.bodyOmitted}, #{e.createTime})")
    int insertV2WithId(@Param("e") HttpExchange exchange);

    /**
     * 只写 v2（切读 + 旧表只读之后的唯一写目标）：主键由 v2 自增生成，并回填到实体上。
     *
     * <p>不能复用 {@link #insertV2WithId} —— 那时实体还没有 id，塞进去就是 NULL，
     * 接口返回的 exchangeId 也会是空。</p>
     */
    @Insert("INSERT INTO http_exchange_v2 "
            + "(task_id, user_id, session_id, label, method, url, request_headers, request_cookies, "
            + " request_body, response_status, response_headers, response_body, body_hash, elapsed_ms, "
            + " error, tls_info, artifact_path, console_log, tags, source, body_truncated, "
            + " body_omitted, create_time) VALUES "
            + "(#{e.taskId}, #{e.userId}, #{e.sessionId}, #{e.label}, #{e.method}, #{e.url}, "
            + " #{e.requestHeaders}, #{e.requestCookies}, #{e.requestBody}, #{e.responseStatus}, "
            + " #{e.responseHeaders}, #{e.responseBody}, #{e.bodyHash}, #{e.elapsedMs}, #{e.error}, "
            + " #{e.tlsInfo}, #{e.artifactPath}, #{e.consoleLog}, #{e.tags}, #{e.source}, "
            + " #{e.bodyTruncated}, #{e.bodyOmitted}, #{e.createTime})")
    @Options(useGeneratedKeys = true, keyProperty = "e.id", keyColumn = "id")
    int insertV2(@Param("e") HttpExchange exchange);
    /** 读路径切 v2：按主键取一条。 */
    @Select("SELECT * FROM http_exchange_v2 WHERE id = #{id}")
    HttpExchange selectV2ById(@Param("id") Long id);

    /** 读路径切 v2：分页（wrapper 由 service 传入，条件与 v1 那段一致）。 */
    @Select("SELECT * FROM http_exchange_v2 ${ew.customSqlSegment}")
    IPage<HttpExchange> selectV2Page(Page<HttpExchange> page,
                                     @Param(Constants.WRAPPER) Wrapper<HttpExchange> wrapper);

    /** 双写一致性采样用：v2 行数。 */
    @Select("SELECT COUNT(*) FROM http_exchange_v2")
    long countV2();
}
