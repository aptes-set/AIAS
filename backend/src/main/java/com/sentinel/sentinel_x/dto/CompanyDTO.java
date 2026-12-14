package com.sentinel.sentinel_x.dto;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

import java.util.ArrayList;
import java.util.List;

/** 公司创建/更新入参：名字 + logo + 一批归属规则（可空）。 */
public class CompanyDTO {

    @NotBlank(message = "公司名不能为空")
    @Size(max = 128, message = "公司名最长 128")
    private String name;

    @Size(max = 512, message = "logo 最长 512")
    private String logo;

    /** 一次最多 200 条（与 Python 侧 validate_input_bounds 同口径）。 */
    @Size(max = 200, message = "一次最多 200 条规则")
    private List<@Valid CompanyScopeInputDTO> inputs = new ArrayList<>();

    @Size(max = 255, message = "reason 最长 255")
    private String reason;

    public String getName() { return name; }
    public void setName(String name) { this.name = name; }

    public String getLogo() { return logo; }
    public void setLogo(String logo) { this.logo = logo; }

    public List<CompanyScopeInputDTO> getInputs() { return inputs; }
    public void setInputs(List<CompanyScopeInputDTO> inputs) {
        this.inputs = inputs == null ? new ArrayList<>() : inputs;
    }

    public String getReason() { return reason; }
    public void setReason(String reason) { this.reason = reason; }
}
