package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.CrawlTaskQueryDTO;
import com.sentinel.sentinel_x.entity.CrawlFinding;
import com.sentinel.sentinel_x.entity.CrawlPage;
import com.sentinel.sentinel_x.entity.CrawlTask;
import com.sentinel.sentinel_x.mapper.CrawlFindingMapper;
import com.sentinel.sentinel_x.mapper.CrawlPageMapper;
import com.sentinel.sentinel_x.mapper.CrawlTaskMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.List;

@Service
@RequiredArgsConstructor
public class CrawlerQueryServiceImpl implements CrawlerQueryService {

    private final CrawlTaskMapper crawlTaskMapper;
    private final CrawlFindingMapper crawlFindingMapper;
    private final CrawlPageMapper crawlPageMapper;

    @Override
    public IPage<CrawlTask> pageTasks(CrawlTaskQueryDTO dto, Long userId) {
        Page<CrawlTask> page = new Page<>(dto.getPageNum(), dto.getPageSize());
        QueryWrapper<CrawlTask> w = new QueryWrapper<>();
        w.eq("user_id", userId);
        if (dto.getStatus() != null && !dto.getStatus().isBlank()) {
            w.eq("status", dto.getStatus());
        }
        if (dto.getKeyword() != null && !dto.getKeyword().isBlank()) {
            w.and(x -> x.like("task_name", dto.getKeyword())
                    .or().like("target_domain", dto.getKeyword()));
        }
        w.orderByDesc("create_time");
        return crawlTaskMapper.selectPage(page, w);
    }

    @Override
    public CrawlTask getTask(Long id, Long userId) {
        CrawlTask t = crawlTaskMapper.selectById(id);
        if (t == null || !t.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "爬虫任务不存在或无权访问");
        }
        return t;
    }

    @Override
    public List<CrawlFinding> listFindings(Long taskId, String type, Long userId) {
        getTask(taskId, userId);
        QueryWrapper<CrawlFinding> w = new QueryWrapper<>();
        w.eq("crawl_task_id", taskId);
        if (type != null && !type.isBlank()) {
            w.eq("finding_type", type);
        }
        w.orderByAsc("risk_level").orderByDesc("id").last("LIMIT 2000");
        return crawlFindingMapper.selectList(w);
    }

    @Override
    public List<CrawlPage> listPages(Long taskId, Long userId) {
        getTask(taskId, userId);
        QueryWrapper<CrawlPage> w = new QueryWrapper<>();
        w.eq("crawl_task_id", taskId).orderByAsc("depth").orderByAsc("id").last("LIMIT 2000");
        return crawlPageMapper.selectList(w);
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public void deleteTask(Long id, Long userId) {
        getTask(id, userId);
        crawlTaskMapper.deleteById(id);
        crawlFindingMapper.delete(new QueryWrapper<CrawlFinding>().eq("crawl_task_id", id));
        crawlPageMapper.delete(new QueryWrapper<CrawlPage>().eq("crawl_task_id", id));
    }
}
