package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.CompanyDTO;
import com.sentinel.sentinel_x.dto.CompanyScopeInputDTO;
import com.sentinel.sentinel_x.service.CompanyService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * 公司归并端点。对 ARTEX {@code server/server.go} 的 6 条 company 路由
 * （{@code listCompanies} / {@code createCompany} / {@code getCompany} /
 * {@code deleteCompany} / {@code addScope} / {@code reattribute}）+ 2 条加强
 * （{@code GET /scope}、{@code PUT /scope}）。
 *
 * <p>权限点复用资产模块（{@code asset:list/add/edit/delete}）：公司归属与资产同属一个
 * 权限域，新造 {@code company:*} 会在 permission 表里多出四行没人分配的记录，
 * 而 {@code @RequirePermission} 是按字符串匹配的，多出来的行只会被忘掉。</p>
 *
 * <p><b>路由顺序有讲究</b>：{@code POST /reattribute} 必须声明在 {@code /{id}} 之前，
 * 否则 {@code reattribute} 会被当成 {@code id} 去解析而 400。</p>
 */
@RestController
@RequestMapping("/api/companies")
public class CompanyController {

    private final CompanyService companyService;

    public CompanyController(CompanyService companyService) {
        this.companyService = companyService;
    }

    @GetMapping
    @RequirePermission("asset:list")
    public Result<List<Map<String, Object>>> list() {
        return Result.success(companyService.listCompanies());
    }

    @PostMapping
    @RequirePermission("asset:add")
    public Result<Map<String, Object>> create(@Valid @RequestBody CompanyDTO dto) {
        return Result.success(companyService.createCompany(dto));
    }

    /**
     * 重算归属。声明在 {@code /{id}} 之前——否则 {@code POST /api/companies/reattribute}
     * 会先匹配到 {@code /{id}}（{@code id} 解析失败 → 400），这是 Starlette 之外的
     * Spring 也会踩的同一个坑。
     */
    @PostMapping("/reattribute")
    @RequirePermission("asset:edit")
    public Result<Map<String, Object>> reattribute() {
        return Result.success(companyService.recomputeAttribution());
    }

    @GetMapping("/{id}")
    @RequirePermission("asset:list")
    public Result<Map<String, Object>> get(@PathVariable("id") Long id) {
        return Result.success(companyService.getCompany(id));
    }

    @DeleteMapping("/{id}")
    @RequirePermission("asset:delete")
    public Result<Integer> delete(@PathVariable("id") Long id,
                                 @RequestParam(value = "delete_assets", defaultValue = "false")
                                 boolean deleteAssets) {
        return Result.success(companyService.deleteCompany(id, deleteAssets));
    }

    @GetMapping("/{id}/scope")
    @RequirePermission("asset:list")
    public Result<Map<String, Object>> getScope(@PathVariable("id") Long id) {
        return Result.success(companyService.getCompany(id));
    }

    @PostMapping("/{id}/scope")
    @RequirePermission("asset:add")
    public Result<Map<String, Object>> addScope(@PathVariable("id") Long id,
                                               @RequestBody ScopeBody body) {
        return Result.success(companyService.addScope(id, body.getInputs(), body.getReason()));
    }

    @PutMapping("/{id}/scope")
    @RequirePermission("asset:edit")
    public Result<Map<String, Object>> updateScope(@PathVariable("id") Long id,
                                                  @RequestBody ScopeBody body) {
        return Result.success(companyService.updateScope(id, body.getInputs(), body.getReason()));
    }

    /** 规则批量的请求体：{@code {"inputs": [...], "reason": "..."}}。 */
    public static class ScopeBody {
        private List<CompanyScopeInputDTO> inputs;
        private String reason;

        public List<CompanyScopeInputDTO> getInputs() { return inputs; }
        public void setInputs(List<CompanyScopeInputDTO> inputs) { this.inputs = inputs; }

        public String getReason() { return reason; }
        public void setReason(String reason) { this.reason = reason; }
    }
}
