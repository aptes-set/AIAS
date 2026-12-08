# AIAS 网络依赖与代理/镜像清单

- 日期：2026-12-08
- 测试：本机 TCP 443 连通性（不代表带宽/稳定性）
- 原则：**优先国内镜像/离线资产，不默认全局代理**

---

## 1. 结论

本项目正常开发不需要全局梯子。

```text
Maven      → 阿里云镜像
npm        → npmmirror（已配置）
pip        → 阿里云/腾讯云/华为云镜像
Git        → Gitee（已配置）
Docker     → 国内 registry mirror 或 Docker Desktop 代理
LLM        → DeepSeek / DashScope 可直连；OpenAI 需要代理
```

真正需要代理的只有：

```text
GitHub（clone / release / API / Advisory）
OpenAI API
Gemini
HuggingFace（仅下载模型时）
Docker Hub（没有配置 mirror 时）
```

---

## 2. 实测连通性

| 目标 | 443 测试 | 是否必须代理 | 替代 |
|---|---|---|---|
| Gitee | OK | 否 | 当前 remote 已是 Gitee |
| GitHub | FAIL | 是 | Gitee / 离线包 |
| api.github.com | FAIL | 是 | 国内镜像/离线 advisory |
| Maven Central | TCP OK，但依赖下载会卡/超时 | 否，建议绕开 | 阿里云 Maven |
| maven.aliyun.com | OK | 否 | 首选 |
| registry.npmjs.org | OK | 否 | 可用 |
| registry.npmmirror.com | OK | 否 | 当前 npm registry |
| pypi.org | FAIL | 是（或镜像） | 阿里云/腾讯/华为 PyPI |
| pypi.tuna.tsinghua.edu.cn | FAIL | 是（或换镜像） | 阿里云/腾讯/华为 |
| mirrors.aliyun.com | OK | 否 | 首选 |
| mirrors.cloud.tencent.com | OK | 否 | 备选 |
| repo.huaweicloud.com | OK | 否 | 备选 |
| registry-1.docker.io | FAIL | 是（或 mirror） | 阿里云/ DaoCloud / 1ms |
| ghcr.io | OK | 否 | 可用 |
| docker.m.daocloud.io | OK | 否 | Docker mirror |
| docker.1ms.run | OK | 否 | Docker mirror |
| registry.cn-hangzhou.aliyuncs.com | OK | 否 | Docker mirror |
| Playwright CDN | OK | 否 | 浏览器下载可用 |
| OpenAI API | FAIL | 是 | DeepSeek / DashScope / 代理 |
| api.deepseek.com | OK | 否 | 首选国内 LLM |
| dashscope.aliyuncs.com | OK | 否 | 备选 |
| api.anthropic.com | OK | 否 | 可用（若选 Anthropic） |
| Gemini | FAIL | 是 | 不选或代理 |
| HuggingFace | FAIL | 是 | 本地模型/镜像 |
| services.nvd.nist.gov | OK | 否 | 本地 CVE 库优先 |
| www.cisa.gov | OK | 否 | KEV 本地/在线 |
| 百度/搜狗/先知/FreeBuf/看雪/CSDN | OK | 否 | 国内检索 |

---

## 3. 项目各环节

### 3.1 Backend / Maven

Dockerfile：

```text
maven:3.9-eclipse-temurin-17
eclipse-temurin:17-jre-jammy
```

本地 Maven：

```text
当前 settings.xml 没有 mirror
使用临时 settings:
D:\projects\maven-settings-aliyun.xml
```

建议写入长期 settings：

```xml
<mirror>
  <id>aliyun</id>
  <mirrorOf>central</mirrorOf>
  <url>https://maven.aliyun.com/repository/public</url>
</mirror>
```

### 3.2 Frontend / npm

当前 registry：

```text
https://registry.npmmirror.com
```

不需要代理。

### 3.3 AI / pip

当前 pip：

```text
index-url = https://pypi.org/simple
```

本机 `pypi.org` 443 失败，安装会非常慢/超时。建议：

```text
https://mirrors.aliyun.com/pypi/simple/
```

Playwright 包走 npm/pip 镜像；浏览器 CDN 实测 OK。

### 3.4 Docker

当前 Dockerfile 依赖 Docker Hub：

```text
python:3.11-slim
python:3.13-slim
node:22-slim
nginx:1.25-alpine
maven:3.9-eclipse-temurin-17
eclipse-temurin:17-jre-jammy
mysql:8.0
redis:7-alpine
rabbitmq:3-management-alpine
qdrant/qdrant:v1.12.4
```

Docker Hub 443 失败。需要：

```text
Docker Desktop → Settings → Docker Engine → registry-mirrors
```

可选：

```text
https://docker.m.daocloud.io
https://docker.1ms.run
https://registry.cn-hangzhou.aliyuncs.com
```

或者给 Docker Desktop 配代理。

### 3.5 Git / GitHub

当前 remote：

```text
gitee.com/aptes-906/AIAS.git
gitee.com/aptes-906/AIAS-docker.git
```

Gitee 可直连。  
GitHub 只在这些场景需要：

```text
GitHub Release 下载
GitHub Advisory
GitHub 源码/issue
```

项目当前不需要 GitHub 才能跑。

### 3.6 LLM

```text
OpenAI：FAIL，需要代理
DeepSeek：OK，无需代理
DashScope：OK，无需代理
Anthropic：OK，无需代理
Gemini：FAIL，需要代理
```

AIAS 默认 BYOK，可优先 DeepSeek/DashScope。

### 3.7 漏洞数据

```text
NVD：OK
CISA KEV：OK
本地 cve.db：416,408 CVE / 2,717,764 CPE
```

优先本地库，在线刷新失败不阻塞任务。

### 3.8 国内检索

```text
百度 / 搜狗
先知 / 安全客 / FreeBuf / 看雪 / Gitee / CSDN
```

全部实测 OK，不需要代理。

---

## 4. 推荐配置

```text
Maven：阿里云 mirror
npm：npmmirror（已配置）
pip：阿里云 PyPI
Git：Gitee
Docker：国内 registry mirror
LLM：DeepSeek / DashScope
CVE：本地 cve.db
检索：国内社区
```

代理只给：

```text
GitHub
OpenAI
Gemini
HuggingFace
Docker Hub（若不开 mirror）
```

不要让代理接管：

```text
localhost
172.16/12
192.168/16
10/8
sentinel-net
sx-lab-web
MySQL/Redis/RabbitMQ/Qdrant
```

否则本地靶场、Docker DNS、内网 pivot 会被代理打断。

---

## 5. 最卡的三处

```text
1. pip 官方源（pypi.org 443 失败）
2. Docker Hub（registry-1.docker.io 443 失败）
3. GitHub（clone/release/API）
```

Maven Central 属于“能连但慢”，用阿里云镜像即可。
