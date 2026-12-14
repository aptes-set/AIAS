package com.sentinel.sentinel_x.common;

import java.net.InetAddress;
import java.net.UnknownHostException;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * 公司归属规则的解析与归一化。对 ARTEX {@code db/company_scope.go}（269 行）的语义重写。
 *
 * <p>为什么单独一个类而不是塞进 ServiceImpl：这五个函数是**纯函数**（不碰库、不碰事务），
 * 单独放才能被单测直接钉住边界（{@code 999.1.1.1} 是不是 IP、{@code *.a.com} 怎么归一、
 * {@code 京ICP备12345号-1} 归一到什么）。混在 Service 里就只能靠集成测试间接验。</p>
 *
 * <p>与 Python 侧 {@code app/company/scope.py} 的对应关系（两边必须同语义）：</p>
 * <pre>
 *   normalizeIcp      ↔ normalize_icp
 *   normalizeKeyword  ↔ normalize_keyword
 *   looksLikeIp       ↔ looks_like_ip
 *   classify          ↔ classify_input
 *   parse             ↔ parse_scope_input / parse_scope_line
 * </pre>
 */
public final class CompanyScopeParser {

    /** 五种 kind，与 DB 的 {@code ck_company_scope_kind} 逐字一致。 */
    public static final Set<String> KINDS = Set.of("domain", "ip", "cidr", "icp", "keyword");

    /** 单值长度上限（域名 253 / 关键词 255，取严的那个）。 */
    public static final int MAX_VALUE_LEN = 253;

    private static final Pattern ICP_DIGITS = Pattern.compile("[0-9]{4,}");
    private static final Pattern HOST_LABEL = Pattern.compile("[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?");

    private CompanyScopeParser() {
    }

    /** 解析结果。{@code ok=false} 时 {@code error} 说明原因，调用方聚合进 invalid 列表。 */
    public record Parsed(String kind, String domain, String net, String value, String raw, boolean ok,
                         String error) {

        public static Parsed fail(String raw, String error) {
            return new Parsed(null, null, null, null, raw == null ? "" : raw, false, error);
        }

        public boolean hasPayload() {
            return (domain != null && !domain.isEmpty())
                    || (net != null && !net.isEmpty())
                    || (value != null && !value.isEmpty());
        }
    }

    /**
     * 从一行文本判 kind 并归一化。支持三种写法：
     * <ul>
     *   <li>{@code kind:值}（显式，不猜）</li>
     *   <li>裸值（自动判：CIDR → ip → domain → keyword）</li>
     *   <li>{@code *.a.com} / {@code a.com:443} / URL（剥成主机名后按 domain 处理）</li>
     * </ul>
     */
    public static Parsed parse(String rawInput) {
        if (rawInput == null) {
            return Parsed.fail("", "值为空");
        }
        String raw = rawInput.trim();
        if (raw.isEmpty()) {
            return Parsed.fail("", "值为空");
        }
        if (raw.length() > 512) {
            return Parsed.fail(raw, "输入过长（>512）");
        }

        int colon = explicitKindSeparator(raw);
        if (colon > 0) {
            String kind = raw.substring(0, colon).trim().toLowerCase(Locale.ROOT);
            String body = raw.substring(colon + 1).trim();
            if (!KINDS.contains(kind)) {
                return Parsed.fail(raw, "未知 kind：" + kind);
            }
            return parseAs(kind, body, raw);
        }
        // 形如 wildcard:a.com 的写法：前缀是纯字母但不是已知 kind，按写错处理。
        // 只对「纯字母前缀」生效，所以 a.com:443（前缀含点）不会被误判。
        int loose = looseKindPrefix(raw);
        if (loose > 0) {
            return Parsed.fail(raw, "未知 kind：" + raw.substring(0, loose));
        }
        return parseAs(classify(raw), raw, raw);
    }

    /** 按指定 kind 解析（显式路径与自动路径共用，保证两种写法结论一致）。 */
    public static Parsed parseAs(String kind, String body, String raw) {
        if (body == null || body.isEmpty()) {
            return Parsed.fail(raw, "值为空");
        }
        switch (kind) {
            case "domain": {
                String host = scopeHostname(body);
                if (host.isEmpty()) {
                    return Parsed.fail(raw, "不是合法域名：" + body);
                }
                if (!looksLikeDomain(host)) {
                    return Parsed.fail(raw, "不是合法域名：" + body);
                }
                return new Parsed("domain", host, null, null, raw, true, "");
            }
            case "ip": {
                String norm = normalizeCidr(body, true);
                if (norm == null) {
                    return Parsed.fail(raw, "不是合法 IP：" + body);
                }
                return new Parsed("ip", null, norm, null, raw, true, "");
            }
            case "cidr": {
                String norm = normalizeCidr(body, false);
                if (norm == null) {
                    return Parsed.fail(raw, "不是合法 CIDR：" + body);
                }
                return new Parsed("cidr", null, norm, null, raw, true, "");
            }
            case "icp": {
                String norm = normalizeIcp(body);
                if (norm.isEmpty()) {
                    return Parsed.fail(raw, "备案号为空");
                }
                return new Parsed("icp", null, null, norm, raw, true, "");
            }
            case "keyword": {
                String norm = normalizeKeyword(body);
                if (norm.isEmpty()) {
                    return Parsed.fail(raw, "关键词为空");
                }
                return new Parsed("keyword", null, null, norm, raw, true, "");
            }
            default:
                return Parsed.fail(raw, "未知 kind：" + kind);
        }
    }

    /** 自动判 kind：CIDR → ip → domain → keyword（与 Python 侧 classify_input 同序）。 */
    public static String classify(String value) {
        String v = value == null ? "" : value.trim();
        if (v.isEmpty()) {
            return "keyword";
        }
        if (v.contains("/")) {
            // 这里判的是「结构上像不像 CIDR」，不是「允不允许入库」：
            // 10.0.0.0/8 结构合法但过宽，parseAs("cidr") 才拒它（策略层）。
            // 若这里也套策略，它就退化成 keyword，错误信息会变成"关键词为空"这种误导。
            return structurallyCidr(v) ? "cidr" : "keyword";
        }
        if (looksLikeIp(v)) {
            return "ip";
        }
        String host = scopeHostname(v);
        if (!host.isEmpty() && looksLikeDomain(host)) {
            return "domain";
        }
        return "keyword";
    }

    /**
     * 备案号归一化：小写、去空白、去「京icp备」这类前后缀里的中文/字母噪声，只留
     * 「digits + 可选 -suffix」。
     *
     * <p>为什么不是简单小写：{@code 京ICP备12345号-1}、{@code ICP备12345号-1}、
     * {@code 12345-1} 是同一个备案主体的三种写法，不归一到同一形态就永远匹配不上。</p>
     */
    public static String normalizeIcp(String value) {
        if (value == null) {
            return "";
        }
        String s = value.trim().toLowerCase(Locale.ROOT).replaceAll("\\s+", "");
        if (s.isEmpty()) {
            return "";
        }
        java.util.regex.Matcher m = ICP_DIGITS.matcher(s);
        if (!m.find()) {
            return "";
        }
        String digits = m.group();
        String tail = s.substring(m.end());
        // 只保留「-数字」形式的后缀（-1 / -2 …），允许中间夹中文字（京ICP备12345号-1）
        java.util.regex.Matcher suffix = Pattern.compile("-([0-9]{1,3})(?![0-9])").matcher(tail);
        return suffix.find() ? digits + "-" + suffix.group(1) : digits;
    }

    /** 关键词归一化：小写 + 折叠空白。中文与符号都保留（关键词就是要能对上原文）。 */
    public static String normalizeKeyword(String value) {
        if (value == null) {
            return "";
        }
        return value.trim().toLowerCase(Locale.ROOT).replaceAll("\\s+", " ");
    }

    /** 是不是一个（单个）IP 地址。{@code 999.1.1.1} 这类必须判 false。 */
    public static boolean looksLikeIp(String value) {
        if (value == null) {
            return false;
        }
        String v = value.trim();
        if (v.isEmpty() || v.contains("/")) {
            return false;
        }
        if (v.contains(":")) {
            // IPv6：交给 InetAddress，但先挡掉带 %zone 的形态（不该进 scope）
            if (v.contains("%")) {
                return false;
            }
            try {
                InetAddress addr = InetAddress.getByName(v);
                return addr.getAddress().length == 16;
            } catch (UnknownHostException e) {
                return false;
            }
        }
        String[] parts = v.split("\\.", -1);
        if (parts.length != 4) {
            return false;
        }
        for (String p : parts) {
            if (p.isEmpty() || p.length() > 3) {
                return false;
            }
            for (int i = 0; i < p.length(); i++) {
                if (!Character.isDigit(p.charAt(i))) {
                    return false;
                }
            }
            int n = Integer.parseInt(p);
            if (n < 0 || n > 255) {
                return false;
            }
        }
        return true;
    }

    /**
     * 主机名抽取：{@code https://a.com/x?y=1} → {@code a.com}；{@code *.a.com} →
     * {@code a.com}；{@code a.com:443} → {@code a.com}。抽不出主机名返回空串。
     */
    public static String scopeHostname(String raw) {
        if (raw == null) {
            return "";
        }
        String s = raw.trim().toLowerCase(Locale.ROOT);
        if (s.isEmpty()) {
            return "";
        }
        int scheme = s.indexOf("://");
        if (scheme >= 0) {
            s = s.substring(scheme + 3);
        }
        // 去 path / query / fragment
        for (char stop : new char[]{'/', '?', '#'}) {
            int idx = s.indexOf(stop);
            if (idx >= 0) {
                s = s.substring(0, idx);
            }
        }
        // 去 userinfo
        int at = s.lastIndexOf('@');
        if (at >= 0) {
            s = s.substring(at + 1);
        }
        // 去端口（IPv6 字面量有多个冒号，那种形态不剥）
        int colons = (int) s.chars().filter(c -> c == ':').count();
        if (colons == 1) {
            int c = s.indexOf(':');
            String portPart = s.substring(c + 1);
            if (!portPart.isEmpty() && portPart.chars().allMatch(Character::isDigit)) {
                s = s.substring(0, c);
            }
        }
        // 去通配前缀与结尾点
        while (s.startsWith("*.")) {
            s = s.substring(2);
        }
        if (s.startsWith(".")) {
            s = s.substring(1);
        }
        while (s.endsWith(".")) {
            s = s.substring(0, s.length() - 1);
        }
        return s;
    }

    /** 域名形态校验：至少两段、每段符合 label 规则、总长 ≤253、TLD 不全数字。 */
    public static boolean looksLikeDomain(String host) {
        if (host == null || host.isEmpty() || host.length() > MAX_VALUE_LEN) {
            return false;
        }
        if (looksLikeIp(host)) {
            return false;
        }
        String[] labels = host.split("\\.", -1);
        if (labels.length < 2) {
            return false;
        }
        for (String label : labels) {
            if (!HOST_LABEL.matcher(label).matches()) {
                return false;
            }
        }
        String tld = labels[labels.length - 1];
        return !tld.chars().allMatch(Character::isDigit);
    }

    /**
     * 网段归一化。返回 {@code a.b.c.d/len}（{@code single=true} 时 len 固定为 /32 或 /128）；
     * 非法返回 {@code null}。
     *
     * <p>用 {@code InetAddress.getByName} 会做 DNS 解析，所以先用手写 IP 判定挡一遍，
     * 避免把域名当 IP 去解析（那会变成一次出网请求）。</p>
     */
    public static String normalizeCidr(String value, boolean single) {
        if (value == null) {
            return null;
        }
        String v = value.trim().toLowerCase(Locale.ROOT);
        if (v.isEmpty()) {
            return null;
        }
        String addrPart = v;
        Integer prefix = null;
        int slash = v.indexOf('/');
        if (slash >= 0) {
            addrPart = v.substring(0, slash);
            String prefixPart = v.substring(slash + 1);
            if (!prefixPart.chars().allMatch(Character::isDigit) || prefixPart.isEmpty()) {
                return null;
            }
            prefix = Integer.parseInt(prefixPart);
        }
        boolean v6 = addrPart.contains(":");
        if (v6) {
            if (!looksLikeIp(addrPart)) {
                return null;
            }
            int max = 128;
            if (prefix == null) {
                if (!single) {
                    return null;
                }
                prefix = max;
            }
            if (prefix < 0 || prefix > max) {
                return null;
            }
            return addrPart + "/" + prefix;
        }
        if (!looksLikeIp(addrPart)) {
            return null;
        }
        if (prefix == null) {
            if (!single) {
                return null;
            }
            prefix = 32;
        }
        if (prefix < 0 || prefix > 32) {
            return null;
        }
        // 过宽网段拒绝入库（与 ARTEX / Python 侧一致：IPv4 宽于 /16 视为误填）
        if (!single && prefix < 16) {
            return null;
        }
        return addrPart + "/" + prefix;
    }

    /** 结构上的 CIDR 判定（不套用「过宽拒绝」这条策略）。 */
    static boolean structurallyCidr(String value) {
        int slash = value.indexOf('/');
        if (slash <= 0 || slash == value.length() - 1) {
            return false;
        }
        String addr = value.substring(0, slash);
        String prefixPart = value.substring(slash + 1);
        if (!looksLikeIp(addr) || prefixPart.isEmpty()
                || !prefixPart.chars().allMatch(Character::isDigit)) {
            return false;
        }
        int prefix = Integer.parseInt(prefixPart);
        return prefix >= 0 && prefix <= (addr.contains(":") ? 128 : 32);
    }

    /** 冒号前缀是不是「纯字母但不是已知 kind」的写错形态；是则返回冒号位置，否则 -1。 */
    private static int looseKindPrefix(String raw) {
        int idx = raw.indexOf(':');
        if (idx <= 0 || idx > 16) {
            return -1;
        }
        String head = raw.substring(0, idx);
        if (!head.chars().allMatch(c -> Character.isLetter(c) && c < 128)) {
            return -1;
        }
        return KINDS.contains(head.toLowerCase(Locale.ROOT)) ? -1 : idx;
    }

    /** 显式 kind 分隔符位置；不是显式写法返回 -1。 */
    private static int explicitKindSeparator(String raw) {
        int idx = raw.indexOf(':');
        if (idx <= 0) {
            return -1;
        }
        // 形如 "a.com:443" 的前缀不是 kind：只有前缀本身是已知 kind 才算显式
        String head = raw.substring(0, idx).trim().toLowerCase(Locale.ROOT);
        return KINDS.contains(head) ? idx : -1;
    }
}
