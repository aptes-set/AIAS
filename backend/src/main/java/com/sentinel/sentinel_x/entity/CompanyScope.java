package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;

import java.time.LocalDateTime;

/**
 * 公司归属规则（一条规则只说一件事）。对 ARTEX {@code db/schema.sql:115-148} 的
 * {@code company_scope}。
 *
 * <p>五种 {@code kind}，每种只填自己那一列（DB 侧有 {@code ck_company_scope_payload}
 * 兜住，Java 侧 {@code CompanyScopeParser} 在写入前先判一次，两层都不放过）：</p>
 *
 * <ul>
 *   <li>{@code domain}  → {@link #domain}（小写、无通配前缀；匹配走上缀）</li>
 *   <li>{@code ip}      → {@link #net}（单个地址，规范化为 /32 或 /128）</li>
 *   <li>{@code cidr}    → {@link #net}（网段）</li>
 *   <li>{@code icp}     → {@link #value}（备案号归一化后的值）</li>
 *   <li>{@code keyword} → {@link #value}（名字/别名关键词）</li>
 * </ul>
 *
 * <p>{@code raw} 保留用户原样输入：审计要能回答「他当初写的是什么」，而不是只看到
 * 我们归一化之后的形态。</p>
 */
@TableName("company_scope")
public class CompanyScope {

    @TableId(value = "id", type = IdType.AUTO)
    private Long id;

    private Long companyId;

    private String kind;

    private String domain;

    /** 网段列。**不要**改名叫 network：ARTEX 与 V38 的列名都是 net。 */
    private String net;

    private String value;

    private String raw;

    private String reason;

    private LocalDateTime createdAt;

    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }

    public Long getCompanyId() { return companyId; }
    public void setCompanyId(Long companyId) { this.companyId = companyId; }

    public String getKind() { return kind; }
    public void setKind(String kind) { this.kind = kind; }

    public String getDomain() { return domain; }
    public void setDomain(String domain) { this.domain = domain; }

    public String getNet() { return net; }
    public void setNet(String net) { this.net = net; }

    public String getValue() { return value; }
    public void setValue(String value) { this.value = value; }

    public String getRaw() { return raw; }
    public void setRaw(String raw) { this.raw = raw; }

    public String getReason() { return reason; }
    public void setReason(String reason) { this.reason = reason; }

    public LocalDateTime getCreatedAt() { return createdAt; }
    public void setCreatedAt(LocalDateTime createdAt) { this.createdAt = createdAt; }
}
