# path_roots 收窄报告 · 2026-12-10

- 触发：1B 前置问题 `path_roots` 的"事实调查 + 按工具族拆分"（用户要求放 1B 后）
- 结论：**放行 /etc、/root、/home 整目录的，是"读本地容器文件"的三族工具**（不是 LFI 判定）；
  已收窄为"工作区 + 四个 LFI 标准文件"，其余一律拒绝，并给出改前/改后的**实际读取测试**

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

放行文件（LFI/信息收集标准目标，不含平台凭据）
  /etc/passwd、/etc/hosts、/etc/os-release、/etc/group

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
`path outside allowed roots`，而 `/etc/passwd`、`/etc/hosts`、`/etc/group`、`/etc/os-release`
仍然可读（LFI 验证需要）。

---

## 4. 单测（宿主 + 容器都跑）

```text
tests/test_binary_tools.py::test_path_policy_matrix
  allowed = /app/data/*, /tmp/*, /var/tmp/*, /etc/passwd, /etc/hosts, /etc/group, /etc/os-release
  denied  = /etc/shadow, /etc/gshadow, /etc/sudoers, /etc/ssl/private/*, /root/.ssh/*,
            /home/*/.bashrc, /app/app/main.py, /proc/self/environ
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
