package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import java.time.LocalDateTime;

@Data
@TableName("http_exchange_archive")
public class HttpExchangeArchive {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long origId;
    private Long taskId;
    private String bodySha256;
    private byte[] payload;
    private LocalDateTime archivedAt;
}