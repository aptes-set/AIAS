---
title: WebSocket 安全缺陷
category: web-security
tags: [websocket, ws, cross-origin]
cve_id:
updated: 2026-09-06
---

# WebSocket 安全缺陷原理

WebSocket 握手不受同源策略限制，服务端若不校验 Origin，恶意站点可建立跨站 WebSocket 劫持（CSWSH），以受害者身份收发消息；传输不加密（ws://）、消息级鉴权缺失、订阅频道无授权同样常见。

## 漏洞特征

- 握手响应头缺少 Origin 校验记录，Sec-WebSocket-Origin 任意值接受。
- ws:// 明文传输敏感消息。
- 连接建立后消息可执行业务操作（发送、订阅他人频道）而未再鉴权。

## 检测思路

1. 以伪造 Origin 头发起握手，验证是否成功建立。
2. 已登录会话下从第三方页面建立连接读取消息（CSWSH PoC）。
3. 发送他人频道订阅消息验证授权。

## 修复建议

1. 握手校验 Origin 白名单，未匹配拒绝升级。
2. 生产强制 wss://，消息层携带短期 Token 校验。
3. 订阅/发送动作逐消息鉴权，频道归属校验。
4. 消息频率限制与超时断开。
