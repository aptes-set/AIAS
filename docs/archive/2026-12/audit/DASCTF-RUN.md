# DASCTF 真实题联调记录（2026-10-31）

## 账号/授权

- 用户提供 DASCTF 登录 token（仅本地临时使用，未写入仓库）
- 练习场：`b9bbb32f-f186-458f-b90b-12440c0f6aea`
- 仅使用用户自己的账号、练习场；不批量、不绕平台限制

## 接口

DASCTF 前端使用：

- API base：`/api/v1`
- 认证：`Authorization: Bearer <token>`
- Token 存储：浏览器 `localStorage.token`（不是 Cookie）

关键接口：

| 用途 | 方法/路径 |
|---|---|
| 题目列表 | `GET /api/v1/practice/{practice_id}/challenges/?category=WEB&solved=false&page=1&page_size=100` |
| 启动靶机 | `POST /api/v1/practice/{practice_id}/challenges/{challenge_id}/target/` |
| 查询靶机 | `GET /api/v1/practice/{practice_id}/challenges/{challenge_id}/target/` |
| 提交 flag | `POST /api/v1/practice/{practice_id}/challenges/{challenge_id}/submit/`，body `{"flag":"..."}` |
| 删除靶机 | `DELETE /api/v1/practice/{practice_id}/challenges/{challenge_id}/target/` |

## 实跑题目

- 题目：`[0CTF 2016]piapiapia`（WEB，Easy）
- 靶机：`http://211ff9aec318cdfdbeb37fd5.http-ctf2.dasctf.com:80/`
- 源码：`/www.zip` 可下载
- 漏洞：PHP 反序列化字符串逃逸 + `file_get_contents()` 读取 `config.php`
- Payload 核心：`"where"*34 + '";}s:5:"photo";s:10:"config.php";}'`，以 `nickname[]` 数组提交
- 读取结果：`config.php` 中 `$flag`
- Flag：`CTF2{d5df4cbd-4af4-40b4-823b-a7aacff7a723}`
- 提交结果：

```json
{"attempt":2,"earned_points":1,"is_correct":true,"is_solved":true,"points":1}
```

- 靶机已删除（`DELETE target/` 返回 operation_success）

## 说明

- 题目源码/利用脚本只保存在 `artifacts/backups/`（git-ignored）
- token 未写入仓库；使用后由用户自行退出登录失效
- 该流程可迁移到 BUUCTF，但 BUUCTF 是独立平台，需要单独的 token/API

## FishJoy / 百万富翁（真实浏览器 + JS 反混淆）

- Target: `http://ad26c745d40d6bc02bb5a525.http-ctf2.dasctf.com:80`
- Target ID: `ad26c745-63ad-4bfc-be06-39c0b96128e0`
- Challenge: `百万富翁`
- Challenge ID: `15f1e225-8d58-4e53-9cd7-41eef7df8444`（由 `/api/v1/targets/my/non-competition/` 反查）
- 页面：Fish Joy HTML5（Canvas 游戏）
- 真实浏览器：Chromium，11 个 JS，39 条 HAR
- JS 反混淆：`Player.js` 中 RC4 字符串，恢复出：
  - coin == 200 -> alert `DASCTF{d91c2bd2d78dfc9`
  - coin > 1000000 -> alert `28169f1f35c88c1a2}`
- 完整 flag：`DASCTF{d91c2bd2d78dfc928169f1f35c88c1a2}`
- 提交结果：

```json
{"attempt":1,"earned_points":1,"is_correct":true,"is_solved":true,"points":1}
```

- 该题 `total_sub_flag_count=3`，当前已提交主 flag 并 `is_solved=true`；另两个子 flag 未提交。
- 靶机仍在运行（按用户目标保留）。

## Target 反查

`GET /api/v1/targets/my/non-competition/` 返回：

- `id` / `access_url`
- `challenge_id`
- `name` / `description`
- `status` / `expires_at`

提交前必须用 `access_url` 反查 challenge_id，避免像之前一样把 flag 提交到错误 challenge。