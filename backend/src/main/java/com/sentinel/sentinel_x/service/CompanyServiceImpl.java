package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.UpdateWrapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.CompanyScopeParser;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.CompanyDTO;
import com.sentinel.sentinel_x.dto.CompanyScopeInputDTO;
import com.sentinel.sentinel_x.entity.Asset;
import com.sentinel.sentinel_x.entity.Company;
import com.sentinel.sentinel_x.entity.CompanyScope;
import com.sentinel.sentinel_x.mapper.AssetMapper;
import com.sentinel.sentinel_x.mapper.CompanyMapper;
import com.sentinel.sentinel_x.mapper.CompanyScopeMapper;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * 公司归并实现。对 ARTEX {@code db/companies.go}（770 行）的语义重写。
 *
 * <p>三个容易写错的地方，都在这里定死：</p>
 *
 * <ol>
 *   <li><b>nkey 唯一</b>：同一家公司用三种写法进来（{@code Acme} / {@code acme } /
 *       {@code ACME}）必须落到同一行。所以插入前先按 nkey 查，查不到才 insert，
 *       insert 撞唯一键（并发）再查一次——用异常兜并发，不用「先查后插」赌。</li>
 *   <li><b>两种解析顺序故意不同</b>：{@link #resolveCompanyWithIcp} 是 icp → domain → ip
 *       （「哪家公司是这个目标的主人」，icp 是最强证据）；{@link #recomputeAttribution}
 *       是 domain → ip → icp（「按规则归类一批资产」，域名后缀最稳）。<b>这不是 bug</b>，
 *       改一处必须同步另处的测试。</li>
 *   <li><b>显式归属不被覆盖</b>：{@code company_source='explicit'} 的资产重算时一律跳过，
 *       否则人工核过的归属会被下一次重算抹掉。</li>
 * </ol>
 */
@Service
public class CompanyServiceImpl implements CompanyService {

    private final CompanyMapper companyMapper;
    private final CompanyScopeMapper scopeMapper;
    private final AssetMapper assetMapper;

    public CompanyServiceImpl(CompanyMapper companyMapper,
                              CompanyScopeMapper scopeMapper,
                              AssetMapper assetMapper) {
        this.companyMapper = companyMapper;
        this.scopeMapper = scopeMapper;
        this.assetMapper = assetMapper;
    }

    // ------------------------------------------------------------------ 查

    @Override
    public List<Map<String, Object>> listCompanies() {
        QueryWrapper<Company> wrapper = new QueryWrapper<>();
        wrapper.orderByAsc("nkey");
        List<Map<String, Object>> out = new ArrayList<>();
        for (Company company : companyMapper.selectList(wrapper)) {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("id", company.getId());
            item.put("name", company.getName());
            item.put("nkey", company.getNkey());
            item.put("logo", company.getLogo());
            item.put("createdAt", company.getCreatedAt());
            item.put("updatedAt", company.getUpdatedAt());
            item.put("scopeCount", scopeMapper.selectCount(
                    new QueryWrapper<CompanyScope>().eq("company_id", company.getId())));
            item.put("assetCount", assetMapper.selectCount(
                    new QueryWrapper<Asset>().eq("company_id", company.getId())));
            out.add(item);
        }
        return out;
    }

    @Override
    public Map<String, Object> getCompany(Long id) {
        Company company = companyMapper.selectById(id);
        if (company == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "公司不存在：" + id);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("id", company.getId());
        out.put("name", company.getName());
        out.put("nkey", company.getNkey());
        out.put("logo", company.getLogo());
        out.put("createdAt", company.getCreatedAt());
        out.put("updatedAt", company.getUpdatedAt());
        out.put("scope", scopeOf(id));
        return out;
    }

    private List<Map<String, Object>> scopeOf(Long companyId) {
        QueryWrapper<CompanyScope> wrapper = new QueryWrapper<>();
        wrapper.eq("company_id", companyId).orderByAsc("id");
        List<Map<String, Object>> out = new ArrayList<>();
        for (CompanyScope rule : scopeMapper.selectList(wrapper)) {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("id", rule.getId());
            item.put("kind", rule.getKind());
            item.put("domain", rule.getDomain());
            item.put("net", rule.getNet());
            item.put("value", rule.getValue());
            item.put("raw", rule.getRaw());
            item.put("reason", rule.getReason());
            item.put("createdAt", rule.getCreatedAt());
            out.add(item);
        }
        return out;
    }

    // ------------------------------------------------------------------ 写

    @Override
    @Transactional
    public Map<String, Object> createCompany(CompanyDTO dto) {
        String name = dto.getName() == null ? "" : dto.getName().trim();
        String nkey = nkey(name);
        if (nkey.isEmpty()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "公司名归一化后为空");
        }
        Company existing = findByNkey(nkey);
        boolean created = false;
        if (existing == null) {
            Company company = new Company();
            company.setName(name);
            company.setNkey(nkey);
            company.setLogo(dto.getLogo() == null ? "" : dto.getLogo());
            company.setCreatedAt(LocalDateTime.now());
            company.setUpdatedAt(LocalDateTime.now());
            try {
                companyMapper.insert(company);
                created = true;
                existing = company;
            } catch (DuplicateKeyException concurrent) {
                // 并发插入：唯一键兜住，回来查一次即可（不重试、不吞错）
                existing = findByNkey(nkey);
                if (existing == null) {
                    throw concurrent;
                }
            }
        }
        Map<String, Object> scopeResult = addScope(existing.getId(), dto.getInputs(),
                dto.getReason() == null ? "" : dto.getReason());
        Map<String, Object> out = new LinkedHashMap<>(getCompany(existing.getId()));
        out.put("created", created);
        out.put("scopeResult", scopeResult);
        return out;
    }

    @Override
    @Transactional
    public int deleteCompany(Long id, boolean deleteAssets) {
        Company company = companyMapper.selectById(id);
        if (company == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "公司不存在：" + id);
        }
        int affected;
        if (deleteAssets) {
            // 真删资产（逻辑删除：Asset 上的 @TableLogic 会把 deleted 置 1）
            affected = assetMapper.delete(new QueryWrapper<Asset>().eq("company_id", id));
        } else {
            UpdateWrapper<Asset> clear = new UpdateWrapper<>();
            clear.eq("company_id", id)
                    .set("company_id", null)
                    .set("company_source", null);
            affected = assetMapper.update(null, clear);
        }
        // company_scope 由 FK ON DELETE CASCADE 一起删；MyBatis 这里删主表即可
        companyMapper.deleteById(id);
        return affected;
    }

    @Override
    @Transactional
    public Map<String, Object> addScope(Long id, List<CompanyScopeInputDTO> inputs, String reason) {
        requireCompany(id);
        List<Map<String, Object>> added = new ArrayList<>();
        List<String> skipped = new ArrayList<>();
        List<Map<String, Object>> invalid = new ArrayList<>();
        String defaultReason = reason == null ? "" : reason;

        if (inputs != null && inputs.size() > 200) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "一次最多 200 条规则");
        }
        for (CompanyScopeInputDTO input : inputs == null ? List.<CompanyScopeInputDTO>of() : inputs) {
            if (input == null) {
                continue;
            }
            String rawValue = input.getValue();
            // 显式 kind 优先；kind 留空则交给 parse 自动判（parse 内部也用 classify）
            String line = input.getKind() == null || input.getKind().isBlank()
                    ? rawValue
                    : input.getKind().trim().toLowerCase(Locale.ROOT) + ":" + rawValue;
            CompanyScopeParser.Parsed parsed = CompanyScopeParser.parse(line);
            if (!parsed.ok() || !parsed.hasPayload()) {
                Map<String, Object> bad = new LinkedHashMap<>();
                bad.put("raw", rawValue);
                bad.put("error", parsed.error());
                invalid.add(bad);
                continue;
            }
            if (exists(id, parsed)) {
                skipped.add(rawValue);
                continue;
            }
            CompanyScope rule = new CompanyScope();
            rule.setCompanyId(id);
            rule.setKind(parsed.kind());
            rule.setDomain(parsed.domain());
            rule.setNet(parsed.net());
            rule.setValue(parsed.value());
            rule.setRaw(parsed.raw() == null ? "" : parsed.raw());
            rule.setReason(input.getReason() == null || input.getReason().isBlank()
                    ? defaultReason : input.getReason());
            rule.setCreatedAt(LocalDateTime.now());
            try {
                scopeMapper.insert(rule);
                Map<String, Object> ok = new LinkedHashMap<>();
                ok.put("id", rule.getId());
                ok.put("kind", rule.getKind());
                ok.put("value", firstNonNull(rule.getDomain(), rule.getNet(), rule.getValue()));
                added.add(ok);
            } catch (DuplicateKeyException race) {
                // 并发下同一规则被两条请求同时加：唯一键兜住，按"已存在"处理
                skipped.add(rawValue);
            }
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("companyId", id);
        out.put("added", added);
        out.put("skipped", skipped);
        out.put("invalid", invalid);
        out.put("version", countScope(id));
        return out;
    }

    @Override
    @Transactional
    public Map<String, Object> updateScope(Long id, List<CompanyScopeInputDTO> inputs, String reason) {
        requireCompany(id);
        scopeMapper.delete(new QueryWrapper<CompanyScope>().eq("company_id", id));
        Map<String, Object> result = addScope(id, inputs, reason);
        result.put("replaced", true);
        return result;
    }

    // ------------------------------------------------------------------ 解析 / 重算

    @Override
    public Long resolveCompanyWithIcp(String rootDomain, String ip, String icp) {
        // 顺序：icp → domain → ip。**故意与 recomputeAttribution 相反，不是 bug**
        // （见接口 javadoc 与类头注释第 2 条）。
        String icpKey = CompanyScopeParser.normalizeIcp(icp);
        if (!icpKey.isEmpty()) {
            CompanyScope hit = firstScope(new QueryWrapper<CompanyScope>()
                    .eq("kind", "icp").eq("value", icpKey).orderByAsc("id"));
            if (hit != null) {
                return hit.getCompanyId();
            }
        }
        String host = CompanyScopeParser.scopeHostname(rootDomain);
        if (!host.isEmpty()) {
            Long byDomain = resolveByDomainSuffix(host);
            if (byDomain != null) {
                return byDomain;
            }
        }
        if (ip != null && !ip.isBlank()) {
            Long byNet = resolveByNet(ip.trim());
            if (byNet != null) {
                return byNet;
            }
        }
        return null;
    }

    @Override
    @Transactional
    public Map<String, Object> recomputeAttribution() {
        // 顺序：domain → ip → icp（ARTEX recomputeAttributionTx 的口径）。
        List<CompanyScope> rules = scopeMapper.selectList(new QueryWrapper<CompanyScope>().orderByAsc("id"));
        List<CompanyScope> domainRules = new ArrayList<>();
        List<CompanyScope> netRules = new ArrayList<>();
        List<CompanyScope> icpRules = new ArrayList<>();
        for (CompanyScope rule : rules) {
            switch (rule.getKind()) {
                case "domain" -> domainRules.add(rule);
                case "ip", "cidr" -> netRules.add(rule);
                case "icp" -> icpRules.add(rule);
                default -> { }
            }
        }
        // domain 规则按域名长度倒序：最长后缀优先（a.b.example.com 先命中 a.b.example.com）
        domainRules.sort((a, b) -> Integer.compare(hostLen(b), hostLen(a)));

        int scanned = 0;
        int attributed = 0;
        int skippedExplicit = 0;
        List<String> warnings = new ArrayList<>();

        QueryWrapper<Asset> all = new QueryWrapper<>();
        all.orderByAsc("id");
        for (Asset asset : assetMapper.selectList(all)) {
            scanned++;
            if ("explicit".equals(asset.getCompanySource())) {
                skippedExplicit++;
                continue;
            }
            Long companyId = null;
            String host = CompanyScopeParser.scopeHostname(asset.getTarget());
            for (CompanyScope rule : domainRules) {
                if (!host.isEmpty() && matchesDomain(host, rule.getDomain())) {
                    companyId = rule.getCompanyId();
                    break;
                }
            }
            if (companyId == null && asset.getTarget() != null) {
                String target = asset.getTarget().trim();
                for (CompanyScope rule : netRules) {
                    if (rule.getNet() != null && netContains(rule.getNet(), target)) {
                        companyId = rule.getCompanyId();
                        break;
                    }
                }
            }
            if (companyId == null) {
                for (CompanyScope rule : icpRules) {
                    if (rule.getValue() != null && asset.getAssetName() != null
                            && asset.getAssetName().toLowerCase(Locale.ROOT)
                            .contains(rule.getValue())) {
                        companyId = rule.getCompanyId();
                        break;
                    }
                }
            }
            if (companyId == null) {
                continue;
            }
            UpdateWrapper<Asset> update = new UpdateWrapper<>();
            update.eq("id", asset.getId())
                    .set("company_id", companyId)
                    .set("company_source", "scope");
            assetMapper.update(null, update);
            attributed++;
        }

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("scanned", scanned);
        out.put("attributed", attributed);
        out.put("skippedExplicit", skippedExplicit);
        out.put("rules", rules.size());
        out.put("warnings", warnings);
        return out;
    }

    // ------------------------------------------------------------------ 内部

    /** 名字归一化键：小写 + 折叠空白 + 去零宽字符。与 Python 侧 company_nkey 同口径。 */
    public static String nkey(String name) {
        if (name == null) {
            return "";
        }
        return name.trim().toLowerCase(Locale.ROOT)
                .replaceAll("[\\u200b-\\u200d\\ufeff]", "")
                .replaceAll("\\s+", " ");
    }

    private Company findByNkey(String nkey) {
        return firstCompany(new QueryWrapper<Company>().eq("nkey", nkey));
    }

    private void requireCompany(Long id) {
        if (id == null || companyMapper.selectById(id) == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "公司不存在：" + id);
        }
    }

    private long countScope(Long id) {
        return scopeMapper.selectCount(new QueryWrapper<CompanyScope>().eq("company_id", id));
    }

    private boolean exists(Long companyId, CompanyScopeParser.Parsed parsed) {
        QueryWrapper<CompanyScope> wrapper = new QueryWrapper<>();
        wrapper.eq("company_id", companyId).eq("kind", parsed.kind());
        switch (parsed.kind()) {
            case "domain" -> wrapper.eq("domain", parsed.domain());
            case "ip", "cidr" -> wrapper.eq("net", parsed.net());
            default -> wrapper.eq("value", parsed.value());
        }
        return scopeMapper.selectCount(wrapper) > 0;
    }

    private Long resolveByDomainSuffix(String host) {
        QueryWrapper<CompanyScope> wrapper = new QueryWrapper<>();
        wrapper.eq("kind", "domain").orderByDesc("id");
        for (CompanyScope rule : scopeMapper.selectList(wrapper)) {
            if (rule.getDomain() != null && matchesDomain(host, rule.getDomain())) {
                return rule.getCompanyId();
            }
        }
        return null;
    }

    private Long resolveByNet(String ip) {
        QueryWrapper<CompanyScope> wrapper = new QueryWrapper<>();
        wrapper.in("kind", "ip", "cidr").orderByAsc("id");
        for (CompanyScope rule : scopeMapper.selectList(wrapper)) {
            if (rule.getNet() != null && netContains(rule.getNet(), ip)) {
                return rule.getCompanyId();
            }
        }
        return null;
    }

    /** 后缀匹配：{@code a.example.com} 命中规则 {@code example.com}，但 {@code xexample.com} 不命中。 */
    static boolean matchesDomain(String host, String ruleDomain) {
        if (host == null || ruleDomain == null || ruleDomain.isEmpty()) {
            return false;
        }
        String h = host.toLowerCase(Locale.ROOT);
        String r = ruleDomain.toLowerCase(Locale.ROOT);
        return h.equals(r) || h.endsWith("." + r);
    }

    /**
     * 网段包含判断。{@code ruleNet} 形如 {@code 10.0.0.0/8} 或 {@code 1.2.3.4/32}；
     * {@code target} 是 IP 或主机名——主机名这里直接判 false（域名不走网段规则）。
     */
    static boolean netContains(String ruleNet, String target) {
        if (target == null || target.isEmpty() || ruleNet == null || ruleNet.isEmpty()) {
            return false;
        }
        if (!CompanyScopeParser.looksLikeIp(target)) {
            return false;
        }
        int slash = ruleNet.indexOf('/');
        if (slash < 0) {
            return ruleNet.equals(target);
        }
        String base = ruleNet.substring(0, slash);
        int prefix;
        try {
            prefix = Integer.parseInt(ruleNet.substring(slash + 1));
        } catch (NumberFormatException e) {
            return false;
        }
        boolean v6 = base.contains(":");
        byte[] baseBytes = bytesOf(base);
        byte[] targetBytes = bytesOf(target);
        if (baseBytes == null || targetBytes == null || baseBytes.length != targetBytes.length) {
            return false;
        }
        int bits = v6 ? 128 : 32;
        if (prefix < 0 || prefix > bits) {
            return false;
        }
        int fullBytes = prefix / 8;
        int restBits = prefix % 8;
        for (int i = 0; i < fullBytes; i++) {
            if (baseBytes[i] != targetBytes[i]) {
                return false;
            }
        }
        if (restBits == 0) {
            return true;
        }
        int mask = (0xFF << (8 - restBits)) & 0xFF;
        return (baseBytes[fullBytes] & mask) == (targetBytes[fullBytes] & mask);
    }

    private static byte[] bytesOf(String ip) {
        try {
            java.net.InetAddress addr = java.net.InetAddress.getByName(ip);
            return addr.getAddress();
        } catch (java.net.UnknownHostException e) {
            return null;
        }
    }

    private static int hostLen(CompanyScope rule) {
        return rule.getDomain() == null ? 0 : rule.getDomain().length();
    }

    private static String firstNonNull(String... values) {
        for (String value : values) {
            if (value != null) {
                return value;
            }
        }
        return "";
    }

    private Company firstCompany(QueryWrapper<Company> wrapper) {
        List<Company> rows = companyMapper.selectList(wrapper);
        return rows.isEmpty() ? null : rows.get(0);
    }

    private CompanyScope firstScope(QueryWrapper<CompanyScope> wrapper) {
        List<CompanyScope> rows = scopeMapper.selectList(wrapper);
        return rows.isEmpty() ? null : rows.get(0);
    }
}
