# path_roots 收窄报告 · 2026-12-10

- 触发：1B 前置问题 `path_roots` 的"事实调查 + 按工具族拆分"（用户要求放 1B 后）
- 结论：**放行 /etc、/root、/home 整目录的，是"读本地容器文件"的三族工具**（不是 LFI 判定）；
  已收窄为"工作区 + `/etc/os-release`"（第一轮曾保留 `/etc/passwd` 等四个文件，
  **该前提在第二轮被事实调查推翻，见 §6**），其余一律拒绝，并给出改前/改后的**实际读取测试**

> **更正（2026-12-10 第二轮）**：上一轮建议"保留 /etc/passwd，理由是 LFI 验证标准目标"——
> 这个前提**不成立**。事实调查显示 LFI/traversal 的 `/etc/passwd` 是**发给目标的 URL 载荷**
> （`construct_tools.build_traversal_payloads` / `research/fuzz.py`），不读本地文件；
> 三个本地读工具族没有任何一个需要它。因此第二轮把 `/etc/passwd`、`/etc/hosts`、`/etc/group`
> 一并移除，只保留 `/etc/os-release`（版本识别，且无工具强依赖）。详见 §6。

---

## 1. 事实调查：谁在用 path_roots

```text
grep within_roots|allowed_roots|path_roots  →  3 个消费方（全部是"读本地文件"）
  app/agent/binary_tools.py       file_type / hash_file / strings_extract /
                                  elf_info / pe_info / pcap_summary / zip_list
  app/agent/ad_endpoint_tools.py  LDAP 端点清单（读本地清单文件）
  app/agent/privacy_tools.py      privacy_file_scan（读本地目录找 PII）
```

**用户提的两个候选，答案是前者**：

| 族 | 是否受 path_roots 约束 | 说明 |
|---|---|---|
| `execute_code` / 文件类工具（读本地容器文件） | **是** | 本次风险面：旧策略下能读 `/etc/shadow`、`/etc/ssl/private`、`/root/.ssh`、`/home/*` |
| LFI / traversal 判定（`lfi_traversal_probe`） | **否** | 它读的是**目标站点的文件**，走 URL/HTTP，不碰本地 `path_roots` |
| `sandbox_*` / `execute_code` 的沙箱 | 否 | 走 sandbox runner 的 workspace + egress 白名单，另一套约束 |

因此按"工具族分开设置"落地时，实际只需要改一处（`path_roots`），
三族工具共享同一套本地读策略；LFI 那侧本来就不该受它影响（审计确认它没有引用）。

---

## 2. 新策略（逐路径，不再整目录）

```text
放行目录（工作区）
  /app/data、/app/data/ctf_attachments、/app/artifacts、/tmp、/var/tmp
  + 宿主临时目录 tempfile.gettempdir()（Windows/macOS 分析样本需要）

放行文件（仅版本识别）
  /etc/os-release      ← 第二轮收窄后只保留这一个（第一轮曾含 passwd/hosts/group，见 §6）

拒绝
  /etc 下其余（shadow、gshadow、sudoers、ssl/private、crontab…）
  /root、/home
  仓库源码目录（/app/app）、/proc/**、任何未列出的路径
```

**移除的根**：`/etc`、`/root`、`/home`、`Path.home()`。
`Path.home()` 在宿主机上等于用户主目录（`.ssh` / `.aws` / 历史记录）——这正是要拒绝的凭据面。
宿主临时目录仍单独放行，所以"分析 `%TEMP%` 里的样本"不受影响。

实现：`app/agent/path_roots.py`（判定顺序：显式拒绝 → 逐文件放行 → 目录白名单）。
新增 `denied_prefixes()` / `allowed_files()` 两个可单测的出口。

---

## 3. 改动前的实际读取测试（不是只改配置）

探针：`docs/evidence/audit-20261210/path_roots_probe.py`
（对同一批路径跑 ①旧白名单 ②新白名单 ③**真实调用 `file_type()`**）

### 3.1 容器内以产品身份 `appuser` 跑（`b7-path-roots-container.txt`）

```text
/etc/shadow              old=True  new=False  real=path outside allowed roots
/etc/gshadow             old=True  new=False  real=path outside allowed roots
/etc/sudoers             old=True  new=False  real=path outside allowed roots
/etc/ssl/private/*.key   old=True  new=False  real=path outside allowed roots
/root/.ssh/id_rsa        old=True  new=False  real=path outside allowed roots
/home/appuser/.bashrc    old=True  new=False  real=path outside allowed roots
/etc/passwd /etc/hosts /etc/group   old=True new=True  real=读到（type=unknown）
/etc/os-release          old=False new=True   real=读到   ← 旧白名单连它都读不了（符号链接）
/app/data /tmp /var/tmp  old=True  new=True   real=读到
/app/app/main.py /proc/self/environ  old=False new=False  real=path outside allowed roots
```

> `appuser` 身份下，shadow/ssl-private 这些本来就被 OS 权限挡了一半，
> 所以"旧策略真的读到了"要在 root 下复现 —— 见 §3.2。

### 3.2 以 root 跑，并把 `binary_tools` 的白名单**整体换回旧实现**（`b7c-path-roots-old-real.txt`）

```text
/etc/shadow              old=True  new=False  real=<读到>
/etc/gshadow             old=True  new=False  real=<读到>
/etc/sudoers             old=True  new=False  real=/etc/sudoers
/etc/ssl/private/*.key   old=True  new=False  real=/etc/ssl/private/dummy.key
/root/.ssh/id_rsa        old=True  new=False  real=/root/.ssh/id_rsa
/home/appuser/.bashrc    old=True  new=False  real=<读到>
```

即：**旧策略下这几个凭据面文件是真的能被工具打开的**；新策略下全部
`path outside allowed roots`。

> 说明：`real` 列是"**旧策略**下真实工具的读取结果"（探针把 `binary_tools` 的白名单与
> `within_roots` 整体换回旧实现）。第一轮曾保留的 `/etc/passwd`、`/etc/hosts`、`/etc/group`
> 在第二轮已移除，最终只留 `/etc/os-release`（见 §6；那里的 `c6/c7` 是收窄后的实测）。

---

## 4. 单测（宿主 + 容器都跑）

```text
tests/test_binary_tools.py::test_path_policy_matrix   （第二轮收窄后的口径）
  allowed = /app/data/*, /tmp/*, /var/tmp/*, /etc/os-release
  denied  = /etc/passwd, /etc/hosts, /etc/group, /etc/shadow, /etc/gshadow, /etc/sudoers,
            /etc/ssl/private/*, /root/.ssh/*, /home/*/.bashrc, /app/app/main.py, /proc/self/environ
宿主：6 passed    容器：16 passed（含 privacy / ad 两族）
```

（判据与平台无关：`within_roots` 两侧都用 `resolve()`，Windows 上 `/etc/passwd`
解析成同一个 `D:\etc\passwd`，规则一致。）

---

## 5. 影响面与后续

```text
受影响：容器内"读本地文件"的三个工具族（binary / privacy / ad_endpoint）——目标行为。
不受影响：LFI/traversal（网络侧）、sandbox/execute_code（另一套 workspace+egress）。
宿主便利性：仍可用 %TEMP%；若确有样本在用户主目录，请先 copy 到 %TEMP%（这是有意的取舍）。
未做：/etc/crontab、/etc/systemd/** 等"非凭据但可能有用"的路径仍被拒；需要时按同一机制逐文件加白。
```

登记为已关闭项：`docs/00-LIMITS-AND-EXCLUSIONS.md` 的 path 白名单条目（见下一条提交）。

---

## 6. 更正：上一轮建议的前提被事实调查推翻

### 6.1 原建议 vs 事实

```text
上一轮建议：/etc/passwd 要保留，因为它是 LFI 验证的标准目标
事实调查（grep 全仓）：
  /etc/passwd 在代码里只出现于——
    app/agent/construct_tools.py:build_traversal_payloads(target="/etc/passwd")
        → 生成 ../../etc/passwd 这类 **URL 载荷**，发给目标站点
    app/research/fuzz.py                 → 同上，LFI 变异载荷表
    app/planner/grounding.py             → 从**远端响应**里识别 /etc/passwd 结构，生成 can_read_file 事实
    app/intent/ctf.py / routers/plan.py  → 剧本与示例里的字符串
    app/sandbox/bwrap.py                 → bwrap 挂 /etc/resolv.conf 与 /etc/hosts（不是 path_roots）
  → 没有任何一个"读本地文件"的工具需要 /etc/passwd
```

### 6.2 点名回答：哪个工具、什么场景、必须读本地 /etc/passwd？

**答不上来。** 逐个核对三个消费方：

| 工具（函数） | 读什么 | 需要 /etc/passwd？ |
|---|---|---|
| `binary_tools.file_type / hash_file / strings_extract / elf_info / pe_info / pcap_summary / zip_list` | 运维/分析人员放进 `/app/data` 的样本 | 否 |
| `privacy_tools.privacy_file_scan` | 指定的本地目录（找 PII） | 否 |
| `ad_endpoint_tools.ldap_search` 的清单文件 | 本地清单（用户名/口令表） | 否 |
| `lfi_traversal_probe`（走 URL） | 目标站点文件 | **不经过 path_roots** |

### 6.3 处置

```text
_ALLOWED_FILES 从 ("/etc/passwd","/etc/hosts","/etc/os-release","/etc/group")
              改为 ("/etc/os-release",)
```

`/etc/os-release` 保留的理由也只写"版本识别、无工具强依赖"（注释里已标），
不是"某工具必须"，更不是"LFI 需要"。

### 6.4 收窄后的实际读取测试（`c6-path-roots-after2.txt` / `c7-path-roots-new-real.txt`）

```text
新策略下真实调用：
  file_type("/etc/os-release") → {'path': '/usr/lib/os-release', 'type': 'unknown', 'size': 286}   ✅ 可读
  file_type("/etc/passwd")     → {'error': 'path outside allowed roots'}                          ✅ 拒绝
矩阵（old / new / old-real 三列，以 root 跑旧实现）：
  /etc/passwd   old=True  new=False  old-real=读到
  /etc/hosts    old=True  new=False  old-real=读到
  /etc/group    old=True  new=False  old-real=读到
  /etc/shadow   old=True  new=False  old-real=读到
  /root/.ssh/*  old=True  new=False  old-real=读到
  /app/data /tmp /var/tmp        old=True  new=True（不变）
单测：test_path_policy_matrix（宿主 6 passed / 容器 16 passed）
```
