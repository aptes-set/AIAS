package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;

import java.time.LocalDateTime;

/**
 * 公司（归属根）。对 ARTEX {@code db/schema.sql:27-38} 的 {@code companies}。
 *
 * <p>{@code nkey} 是名字归一化键：小写 + 折叠空白 + 去零宽字符。它决定
 * 「Acme」与「 acme 」是不是同一家公司，所以**唯一键建在 nkey 上而不是 name 上**。</p>
 */
@TableName("companies")
public class Company {

    @TableId(value = "id", type = IdType.AUTO)
    private Long id;

    /** 原样名字（展示用）。 */
    private String name;

    /** 归一化键（比较、去重用），唯一。 */
    private String nkey;

    private String logo;

    private LocalDateTime createdAt;

    private LocalDateTime updatedAt;

    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }

    public String getName() { return name; }
    public void setName(String name) { this.name = name; }

    public String getNkey() { return nkey; }
    public void setNkey(String nkey) { this.nkey = nkey; }

    public String getLogo() { return logo; }
    public void setLogo(String logo) { this.logo = logo; }

    public LocalDateTime getCreatedAt() { return createdAt; }
    public void setCreatedAt(LocalDateTime createdAt) { this.createdAt = createdAt; }

    public LocalDateTime getUpdatedAt() { return updatedAt; }
    public void setUpdatedAt(LocalDateTime updatedAt) { this.updatedAt = updatedAt; }
}
