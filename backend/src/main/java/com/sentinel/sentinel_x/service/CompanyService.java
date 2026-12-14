package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.dto.CompanyDTO;
import com.sentinel.sentinel_x.dto.CompanyScopeInputDTO;

import java.util.List;
import java.util.Map;

/**
 * 公司归并（对 ARTEX {@code db/companies.go} 的 Python/Java 双端对等实现）。
 *
 * <p>返回 {@code Map<String,Object>} 而不是新建一堆 VO：这些端点的消费方是控制台与
 * AI 中台，字段形状在两侧文档里已经定死（{@code docs/ARTEX-SERVER-PARITY.md}），
 * 多一层 VO 只会多一处要同步的映射。</p>
 */
public interface CompanyService {

    /** 公司列表（含规则条数与资产数）。 */
    List<Map<String, Object>> listCompanies();

    /** 公司详情（含全部规则）；不存在抛 404 语义的业务异常。 */
    Map<String, Object> getCompany(Long id);

    /** 建公司 + 首批规则；同名（nkey 相同）已是同一家，返回原公司并补规则。 */
    Map<String, Object> createCompany(CompanyDTO dto);

    /**
     * 删公司。{@code deleteAssets=true} 时一并删掉归属资产，否则只把 {@code company_id} 置空
     * （资产还在，只是不再归属）。返回被影响的资产数。
     */
    int deleteCompany(Long id, boolean deleteAssets);

    /** 追加规则（已存在的跳过，非法值聚合进 errors，不整批失败）。 */
    Map<String, Object> addScope(Long id, List<CompanyScopeInputDTO> inputs, String reason);

    /** 覆盖式更新规则（先删后加，同一事务）。 */
    Map<String, Object> updateScope(Long id, List<CompanyScopeInputDTO> inputs, String reason);

    /** 按 icp → domain → ip 的顺序解析归属公司 id；解析不到返回 null。 */
    Long resolveCompanyWithIcp(String rootDomain, String ip, String icp);

    /**
     * 重算归属：按规则回填 {@code asset.company_id / company_source='scope'}。
     * 不覆盖 {@code company_source='explicit'}（人工指定优先）。
     *
     * <p><b>故意与 {@link #resolveCompanyWithIcp} 顺序不同，不是 bug</b>：解析是「给一个
     * 目标，哪家公司最像它的主人」，icp 是最强证据；重算是「给一批资产，按规则归类」，
     * 走 ARTEX 的 domain → ip → icp（域名后缀命中最稳，icp 只做兜底）。两处顺序都写进了
     * 各自的注释，改动任意一处都要同步改测试。</p>
     */
    Map<String, Object> recomputeAttribution();
}
