# Sentinel-X 前端（sentinel-x-frontend）

Vue 3 + Vite + TypeScript 单页应用，配合 Element Plus、ECharts、Pinia、Vue Router（history 模式）。

## 技术栈

- Vue 3.5 / Vue Router 4（history 模式，需要服务端回退 `index.html`）
- Vite 8 + TypeScript（`vue-tsc` 类型检查）
- Element Plus + @element-plus/icons-vue
- Pinia 4 状态管理，Axios（`/api` 前缀请求）
- ECharts 6 可视化

## 本地开发

```bash
npm install
npm run dev        # http://localhost:5173，Vite 代理 /api -> http://localhost:8080
npm run build      # 产物输出至 dist/
```

> 注意：Vite 8 要求 Node ≥ 20.19，请勿使用 Node 18。

## Docker 部署

由 `../frontend/Dockerfile` 多阶段构建：

1. **构建阶段**（node:22-alpine）：`npm ci` + `npm run build`，产出 `dist/`
2. **运行阶段**（nginx:1.25-alpine）：静态托管 + HTTPS

Nginx 配置见 `../frontend/nginx.conf`：

- 80 端口强制 301 跳转 443（HTTPS）
- TLS 1.2/1.3，证书挂载自 `../certs`（缺失时 `entrypoint.sh` 自动生成自签名证书）
- `try_files $uri $uri/ /index.html` 支持 history 路由刷新
- `/api/` 反向代理到 `backend:8080`（保留前缀，与开发态 Vite 代理行为一致）
- 静态资源 7 天缓存、gzip、常见安全响应头（HSTS 等）

容器对外暴露 80/443，是整个平台唯一的公网入口。部署步骤见 `../README.md`。
