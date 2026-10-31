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
