package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("scan_task")
public class ScanTask {

    @TableId(type = IdType.AUTO)
    private Long id;
    private String taskName;
    private String target;
    private String scanType;
    private String status;        // 存储 TaskStatus 的 code
    private Integer progress;
    private Long userId;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
    private String errorMsg;
    private String options;      // 扫描选项JSON字符串
    private String resultJson;
    private Boolean autoReport;  // 是否自动生成报告

    // ---- 6.0 V8 新增列 ----
    /** sandbox | real；real 必须带 authorizationRef（DB 层 ck_task_asset_real 兜底） */
    private String assetType;
    /** 授权书编号/存档路径；平台只能校验非空，无法校验真伪 */
    private String authorizationRef;
}
