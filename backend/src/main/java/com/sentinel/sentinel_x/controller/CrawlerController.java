package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.CrawlTaskQueryDTO;
import com.sentinel.sentinel_x.entity.CrawlFinding;
import com.sentinel.sentinel_x.entity.CrawlPage;
import com.sentinel.sentinel_x.entity.CrawlTask;
import com.sentinel.sentinel_x.service.CrawlerQueryService;
import com.sentinel.sentinel_x.service.UserAccountService;
import lombok.RequiredArgsConstructor;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api/crawler")
@RequiredArgsConstructor
public class CrawlerController {

    private final CrawlerQueryService crawlerQueryService;
    private final UserAccountService userAccountService;

    @GetMapping("/tasks")
    @RequirePermission("asset:list")
    public Result<IPage<CrawlTask>> listTasks(CrawlTaskQueryDTO dto) {
        return Result.success(crawlerQueryService.pageTasks(dto, uid()));
    }

    @GetMapping("/tasks/{id}")
    @RequirePermission("asset:list")
    public Result<CrawlTask> getTask(@PathVariable Long id) {
        return Result.success(crawlerQueryService.getTask(id, uid()));
    }

    @GetMapping("/tasks/{id}/findings")
    @RequirePermission("asset:list")
    public Result<List<CrawlFinding>> listFindings(@PathVariable Long id,
                                                   @RequestParam(required = false) String type) {
        return Result.success(crawlerQueryService.listFindings(id, type, uid()));
    }

    @GetMapping("/tasks/{id}/pages")
    @RequirePermission("asset:list")
    public Result<List<CrawlPage>> listPages(@PathVariable Long id) {
        return Result.success(crawlerQueryService.listPages(id, uid()));
    }

    @DeleteMapping("/tasks/{id}")
    @RequirePermission("asset:delete")
    public Result<String> deleteTask(@PathVariable Long id) {
        crawlerQueryService.deleteTask(id, uid());
        return Result.success("删除成功");
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}
