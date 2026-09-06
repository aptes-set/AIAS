package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import java.time.LocalDateTime;

@Data
@TableName("permission")
public class Permission {
    @TableId
    private Long id;
    private String permName;
    private String permCode;
    private String permType;
    private Long parentId;
    private String path;
    private String method;
    private LocalDateTime createTime;
}