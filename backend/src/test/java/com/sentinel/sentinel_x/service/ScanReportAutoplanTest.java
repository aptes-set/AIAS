package com.sentinel.sentinel_x.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.entity.ScanTask;
import org.junit.jupiter.api.Test;

import java.lang.reflect.Method;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** A8-6：报告页要能渲染 stats.autoplan（不依赖数据库）。 */
class ScanReportAutoplanTest {

    private String render(String resultJson) throws Exception {
        // D0：report 的漏洞数据源改为 vulnerability，构造函数新增 vulnerability/evidence 两个 mapper
        // （本用例只测 autoplan 渲染，不触库，传 null 即可）
        ScanReportServiceImpl service = new ScanReportServiceImpl(
                null, null, new ObjectMapper(), null, null, null);
        ScanTask task = new ScanTask();
        task.setResultJson(resultJson);
        Method method = ScanReportServiceImpl.class.getDeclaredMethod(
                "appendAutoplanStats", StringBuilder.class, ScanTask.class);
        method.setAccessible(true);
        StringBuilder sb = new StringBuilder();
        method.invoke(service, sb, task);
        return sb.toString();
    }

    @Test
    void rendersAutoplanStepsAndStopReason() throws Exception {
        String html = render("""
                {"stats":{"autoplan":{
                  "steps":[{"primitive":"http.read_file","ok":false,"rule":"no_control",
                            "probe":{"status":200,"matched":true},
                            "control":{"status":404,"matched":false},
                            "signal":{"kind":"body_regex"}}],
                  "facts":[{"predicate":"has_secret","args":{"kind":"db"}}],
                  "stopped_for":"breakpoint",
                  "next_action":{"primitive":"http.read_file","goal":{"predicate":"has_secret","args":{"kind":"db"}}}
                }}}
                """);
        assertTrue(html.contains("自动规划攻击链"));
        assertTrue(html.contains("http.read_file"));
        assertTrue(html.contains("body_regex"));
        assertTrue(html.contains("breakpoint"));
    }

    @Test
    void skipsWhenNoAutoplanStats() throws Exception {
        assertFalse(render("{\"stats\":{\"findings\":1}}").contains("自动规划攻击链"));
        assertFalse(render(null).contains("自动规划攻击链"));
        assertFalse(render("not-json").contains("自动规划攻击链"));
    }
}
