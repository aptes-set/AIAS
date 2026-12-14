package com.sentinel.sentinel_x.common;

import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * {@link CompanyScopeParser} 的边界单测。
 *
 * <p>这些断言不是「跑通不报错」，而是把 ARTEX / Python 侧已经定死的判定逐条钉住：
 * 哪个算 IP、{@code *.a.com} 怎么归一、{@code 京ICP备12345号-1} 归一到什么、
 * 过宽网段为什么必须拒。</p>
 */
class CompanyScopeParserTest {

    @Test
    void icpIsNormalizedToDigitsAndOptionalSuffix() {
        assertThat(CompanyScopeParser.normalizeIcp("京ICP备12345号-1")).isEqualTo("12345-1");
        assertThat(CompanyScopeParser.normalizeIcp("ICP备12345号")).isEqualTo("12345");
        assertThat(CompanyScopeParser.normalizeIcp(" 12345-2 ")).isEqualTo("12345-2");
        // 没有数字串 = 不是备案号，返回空（调用方按非法处理，而不是塞个空值进库）
        assertThat(CompanyScopeParser.normalizeIcp("北京某某科技有限公司")).isEmpty();
        assertThat(CompanyScopeParser.normalizeIcp(null)).isEmpty();
    }

    @Test
    void keywordKeepsChineseButFoldsCaseAndWhitespace() {
        assertThat(CompanyScopeParser.normalizeKeyword("  Acme   科技 ")).isEqualTo("acme 科技");
    }

    @Test
    void looksLikeIpRejectsOutOfRangeAndHostnames() {
        assertThat(CompanyScopeParser.looksLikeIp("10.0.0.1")).isTrue();
        assertThat(CompanyScopeParser.looksLikeIp("255.255.255.255")).isTrue();
        // 999 越界：InetAddress 会把它当主机名去解析，所以必须前置挡掉
        assertThat(CompanyScopeParser.looksLikeIp("999.1.1.1")).isFalse();
        assertThat(CompanyScopeParser.looksLikeIp("10.0.0.1.5")).isFalse();
        assertThat(CompanyScopeParser.looksLikeIp("a.com")).isFalse();
        assertThat(CompanyScopeParser.looksLikeIp("10.0.0.0/8")).isFalse();
    }

    @Test
    void hostnameIsExtractedFromUrlWildcardAndPort() {
        assertThat(CompanyScopeParser.scopeHostname("https://A.Example.com/path?q=1")).isEqualTo("a.example.com");
        assertThat(CompanyScopeParser.scopeHostname("*.a.example.com")).isEqualTo("a.example.com");
        assertThat(CompanyScopeParser.scopeHostname("a.example.com:443")).isEqualTo("a.example.com");
        assertThat(CompanyScopeParser.scopeHostname("user:pw@a.example.com")).isEqualTo("a.example.com");
        assertThat(CompanyScopeParser.scopeHostname("a.example.com.")).isEqualTo("a.example.com");
    }

    @Test
    void classifyPicksKindInDocumentedOrder() {
        assertThat(CompanyScopeParser.classify("10.0.0.0/8")).isEqualTo("cidr");
        assertThat(CompanyScopeParser.classify("10.0.0.1")).isEqualTo("ip");
        assertThat(CompanyScopeParser.classify("a.example.com")).isEqualTo("domain");
        assertThat(CompanyScopeParser.classify("Acme 科技")).isEqualTo("keyword");
        // 只有一段的 "localhost" 不算域名（至少两段），退化成 keyword
        assertThat(CompanyScopeParser.classify("localhost")).isEqualTo("keyword");
    }

    @Test
    void parseAcceptsExplicitKindAndRejectsUnknown() {
        CompanyScopeParser.Parsed domain = CompanyScopeParser.parse("domain:*.A.example.com");
        assertThat(domain.ok()).isTrue();
        assertThat(domain.kind()).isEqualTo("domain");
        assertThat(domain.domain()).isEqualTo("a.example.com");
        assertThat(domain.raw()).isEqualTo("domain:*.A.example.com");

        CompanyScopeParser.Parsed bad = CompanyScopeParser.parse("wildcard:a.com");
        assertThat(bad.ok()).isFalse();
        assertThat(bad.error()).contains("未知 kind");
    }

    @Test
    void parseRejectsIpOutOfRangeWithoutDnsLookup() {
        CompanyScopeParser.Parsed parsed = CompanyScopeParser.parse("999.1.1.1");
        // 999.1.1.1 既不是 IP 也不是域名（TLD 全数字被拒）→ 落到 keyword，
        // 但显式 ip: 写法必须被判非法
        assertThat(CompanyScopeParser.parse("ip:999.1.1.1").ok()).isFalse();
        assertThat(parsed.ok()).isTrue();
        assertThat(parsed.kind()).isEqualTo("keyword");
    }

    @Test
    void normalizeCidrRejectsTooWideV4AndAcceptsSlash32() {
        assertThat(CompanyScopeParser.normalizeCidr("10.1.2.3", true)).isEqualTo("10.1.2.3/32");
        assertThat(CompanyScopeParser.normalizeCidr("10.0.0.0/8", false)).isNull();
        assertThat(CompanyScopeParser.normalizeCidr("10.1.0.0/16", false)).isEqualTo("10.1.0.0/16");
        assertThat(CompanyScopeParser.normalizeCidr("10.1.2.3", false)).isNull();
        assertThat(CompanyScopeParser.normalizeCidr("10.0.0.0/33", false)).isNull();
    }

    @Test
    void domainRequiresTwoLabelsAndTextualTld() {
        assertThat(CompanyScopeParser.looksLikeDomain("example.com")).isTrue();
        assertThat(CompanyScopeParser.looksLikeDomain("localhost")).isFalse();
        assertThat(CompanyScopeParser.looksLikeDomain("1.2.3.4")).isFalse();
        assertThat(CompanyScopeParser.looksLikeDomain("example.123")).isFalse();
    }
}
