package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.Size;

/**
 * 一条归属规则的入参。{@code kind} 留空时由 {@code CompanyScopeParser.classify} 自动判，
 * 判出来的结果写回库；{@code raw} 不由调用方给，服务端自己填用户原样输入。
 */
public class CompanyScopeInputDTO {

    /** domain / ip / cidr / icp / keyword；留空 = 自动判。 */
    @Size(max = 16, message = "kind 最长 16")
    private String kind;

    /** 裸值或 {@code kind:值} 写法都接受（与 Python 侧 parse_scope_line 同语义）。 */
    @Size(max = 512, message = "单条规则最长 512")
    private String value;

    @Size(max = 255, message = "reason 最长 255")
    private String reason;

    public String getKind() { return kind; }
    public void setKind(String kind) { this.kind = kind; }

    public String getValue() { return value; }
    public void setValue(String value) { this.value = value; }

    public String getReason() { return reason; }
    public void setReason(String reason) { this.reason = reason; }
}
