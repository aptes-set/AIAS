package com.sentinel.sentinel_x.dto;

public class LoginContextDTO {
    private String ip;
    private String deviceCode;

    public String getIp() {
        return ip;
    }
    public String getDeviceCode() {
        return deviceCode;
    }
    public void setIp(String ip) {
        this.ip = ip;
    }
    public void setDeviceCode(String deviceCode) {
        this.deviceCode = deviceCode;
    }



}
