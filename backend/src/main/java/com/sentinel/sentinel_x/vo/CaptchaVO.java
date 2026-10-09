package com.sentinel.sentinel_x.vo;

import lombok.Data;


@Data
public class CaptchaVO {


    /**
     * 验证码唯一标识
     */
    private String uuid;


    /**
     * 图片base64
     */
    private String image;


    public CaptchaVO(String uuid,String image){
        this.uuid=uuid;
        this.image=image;
    }

}