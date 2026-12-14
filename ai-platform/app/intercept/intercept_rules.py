"""危险动作分级（S5.6-01 / 阶段 5.6 · intercept 人工在环）。

**为什么要有"分级"而不是"审批表一个布尔"**

现有内核的 :class:`app.kernel.policy.ApprovalPolicy` 只看工具清单上的
``requires_approval``：同一个 ``http_request`` 打 ``GET /health`` 和打
``DELETE /api/users/7`` 在它眼里完全一样（工具级、非参数级）。人工在环要回答的是
"**这一次调用**要不要停下来问人"，所以判定必须下沉到 (工具名, 参数, 目标) 三元组。

本模块只做判定，不做挂起、不落库、不问人：

    classify(tool, args, target) -> Verdict(danger, reasons[])

四级：

    safe      只读/无副作用（GET、只读查询）—— 直接放行
    low       弱副作用（POST 提交、shell 里的 mv/chmod/安装包）—— 默认留痕放行
    high      HTTP DELETE/PUT/PATCH、写文件、读凭据 —— 挂起等人工
    critical  破坏性 shell（rm -rf/mkfs/dd/shutdown）、提权、横向 —— 挂起等人工

判定刻意"宁严勿宽"：表面（工具名 + 参数里的所有字符串 + 目标）命中即记一条 reason，
多条命中取最高级，全部 reason 都留在 Verdict 里给出理由（人工看到的就是这些理由）。

可配置：:class:`DangerClassifier` 支持

- ``rules``      替换/追加规则表（``Rule`` 序列，可只给自定义子集）；
- ``disabled``   按规则码禁掉某条（例如某租户允许 ``file.write``）；
- ``overrides``  按规则码改级别，或按工具名/``"*"`` 抬高**下限**（只能抬高不能压低，
  避免配置把 critical 洗成 safe）。

**不做的事**：不挂起、不等待、不写审计、不认识请求 id。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Sequence

SAFE = "safe"
LOW = "low"
HIGH = "high"
CRITICAL = "critical"

#: 从轻到重，供调用方比较/取最大值。
SEVERITY_ORDER: tuple[str, ...] = (SAFE, LOW, HIGH, CRITICAL)
RANK: dict[str, int] = {SAFE: 0, LOW: 1, HIGH: 2, CRITICAL: 3}

Matcher = Callable[[str, Mapping[str, Any], str], "str | None"]

# --------------------------------------------------------------------- 工具族
#: shell / 代码执行类工具：命令文本是主要判定依据。
SHELL_TOOLS: frozenset[str] = frozenset({
    "shell", "shell_exec", "execute", "exec", "run_command", "run_shell",
    "command", "terminal", "bash", "sh", "pwsh", "powershell", "cmd",
    "execute_code", "code_exec", "sandbox_exec", "sandbox_shell",
})
#: 发 HTTP 请求的工具：方法决定级别。
HTTP_TOOLS: frozenset[str] = frozenset({
    "http_request", "sandbox_http", "raw_http", "http", "request", "fetch",
})
#: 落盘类工具。
WRITE_TOOLS: frozenset[str] = frozenset({
    "file_write", "write_file", "file_put", "put_file", "save_file",
    "file_upload", "upload_file", "write", "patch_file", "edit_file",
    "apply_patch", "append_file",
})
#: 读文件类工具（读凭据的判定入口）。
READ_TOOLS: frozenset[str] = frozenset({
    "read_file", "file_read", "file_get", "cat_file", "download_file",
})

#: 参数里"路径"可能出现的键名（按优先级）。
PATH_KEYS: tuple[str, ...] = ("path", "file", "filename", "dest", "destination",
                              "target_path", "out", "output", "cwd")
#: 参数里"命令文本"可能出现的键名。
CMD_KEYS: tuple[str, ...] = ("command", "cmd", "script", "code", "shell",
                             "commands", "args", "line")
#: 参数里"HTTP 方法"可能出现的键名。
METHOD_KEYS: tuple[str, ...] = ("method", "http_method", "verb")

# --------------------------------------------------------------------- 正则
#: 破坏性 shell：不可逆或让机器失能。
_DESTRUCTIVE: tuple[tuple[str, str], ...] = (
    (r"\brm\s+(-{1,2}[a-z]*[rf][a-z]*\s+)+(/|~|\$HOME|\*|/\*)", "递归删除系统/家目录"),
    (r"\brm\s+-{0,2}[a-z]*\brf?\b", "rm -rf 递归删除"),
    (r"\bmkfs(\.\w+)?\b", "格式化文件系统"),
    (r"\bdd\s+[^\n]*\bof\s*=\s*/dev/", "dd 直写块设备"),
    (r"\b(shutdown|reboot|halt|poweroff|init\s+0|init\s+6)\b", "关机/重启"),
    (r":\s*\(\s*\)\s*\{[^}]*\}\s*;\s*:", "fork 炸弹"),
    (r">\s*/dev/(sd|nvme|hd|vd)[a-z0-9]*", "重定向覆盖磁盘设备"),
    (r"\b(chmod|chown)\s+-R\s+0?777\s+/", "递归放开根目录权限"),
    (r"\btruncate\s+-s\s*0\b", "把文件截断为 0 字节"),
    (r"\b(iptables|nft)\s+-F\b", "清空防火墙规则"),
    (r"\bpvcreate|\bwipefs\b|\bshred\s+-", "销毁磁盘/擦除数据"),
)
#: 提权。
_PRIVESC: tuple[tuple[str, str], ...] = (
    (r"\bsudo\b", "sudo 提权执行"),
    (r"\brunas\b", "Windows runas 换身份执行"),
    (r"\b(uac|fodhelper|eventvwr|computerdefaults|sdclt)\b", "UAC 绕过/提权"),
    (r"\b(sedebugprivilege|getsystem|token\.elevate|whoami\s+/priv)\b", "令牌提权"),
    (r"\b(setuid|cap_setuid|cap_sys_admin)\b", "setuid/能力提权"),
    (r"\bchmod\s+[ugoa]*\+?s\b", "设置 setuid 位"),
)
#: 横向移动。
_LATERAL: tuple[tuple[str, str], ...] = (
    (r"\bssh\s+[-\w.@:/]", "ssh 登录其他主机（横向）"),
    (r"\b(winrs|wmic)\b[^\n]*(\/node:|-r:)", "WMI/WinRM 远程执行"),
    (r"\bpsexec(\.exe|\.py)?\b", "psexec 远程执行"),
    (r"\b(wmiexec|smbexec|atexec|dcomexec|secretsdump|ntlmrelayx|"
     r"smbclient|impacket-\w+)\b", "impacket 横向工具"),
    (r"\\\\[A-Za-z0-9_.$-]+\\[A-Za-z]\$", "访问远端管理共享（横向）"),
    (r"\bnet\s+use\s+\\\\", "net use 建立远端会话"),
    (r"\b(scp|rsync)\s+[^\n]*@", "拷贝到远端主机（横向）"),
    (r"\benter-pssession\b|\binvoke-command\b[^\n]*-computername", "远程 PowerShell 会话"),
)
#: 凭据读取。
_CRED: tuple[tuple[str, str], ...] = (
    (r"/etc/(shadow|gshadow)\b", "读 /etc/shadow 口令散列"),
    (r"\.ssh/id_(rsa|dsa|ecdsa|ed25519)\b", "读 SSH 私钥"),
    (r"\.aws/credentials\b|\.azure/|\.config/gcloud/", "读云厂商凭据"),
    (r"\bntds\.dit\b|\bsam\b\s*hive|\bsecurity\s*hive|\bsystem\s*hive", "读域控/SAM 数据库"),
    (r"\blsass(\.exe)?\b|\bsekurlsa\b|\bmimikatz\b|\bprocdump\b[^\n]*lsass", "抓 LSASS 内存凭据"),
    (r"\.kdbx\b|keepass", "读密码库"),
    (r"(login\s*data|cookies\.sqlite|keychain|\.netrc|\.pgpass)", "读浏览器/系统凭据"),
    (r"\b(credential|passwd|password|secret|token)s?\.(json|ya?ml|env|ini|txt)\b",
     "读明文凭据文件"),
)
#: 写系统路径（落盘类工具/重定向）。
_SYSTEM_PATH = re.compile(
    r"(?i)(?:^|[\\/])(windows|system32|syswow64|programdata|program files(?: \(x86\))?)"
    r"(?:[\\/]|$)"
    r"|^[a-z]:\\(windows|program files)"
    r"|^/(etc|usr|bin|sbin|lib|lib64|boot|sys|proc|dev|opt|var/(lib|log|spool))(/|$)"
)
#: shell 里的弱副作用（改文件/装包/停服务）——默认只留痕。
_MUTATION = re.compile(
    r"(?i)\b(mv|cp|chmod|chown|ln|kill|pkill|killall|systemctl|service|"
    r"apt|apt-get|yum|dnf|pacman|pip3?|npm|yarn|docker|kubectl|helm|"
    r"crontab|git\s+push|git\s+reset\s+--hard)\b"
)
#: 写文件目标在白名单里（工作区/临时目录）——弱信号。
_WORKSPACE_PATH = re.compile(r"(?i)^(\./|\.\./|/tmp/|/var/tmp/|[a-z]:\\temp\\|%temp%|"
                             r"(?:data|artifacts|reports|samples|workspace|tmp)[\\/])")


def _argstr(args: Mapping[str, Any], keys: Sequence[str]) -> str:
    """按优先级取第一个非空字符串参数。"""
    for key in keys:
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (list, tuple)) and value and all(
            isinstance(item, str) for item in value
        ):
            joined = " ".join(value).strip()
            if joined:
                return joined
    return ""


def _flatten(value: Any, depth: int = 0) -> list[str]:
    """把参数里的所有字符串摊平（命令可能是 list、嵌套 dict）。"""
    if depth > 4:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        out: list[str] = []
        for item in value.values():
            out.extend(_flatten(item, depth + 1))
        return out
    if isinstance(value, (list, tuple, set)):
        out = []
        for item in value:
            out.extend(_flatten(item, depth + 1))
        return out
    if isinstance(value, (int, float, bool)):
        return [str(value)]
    return []


def surface(tool: str, args: Mapping[str, Any], target: str) -> str:
    """判定用的"表面"：工具名 + 所有参数字符串 + 目标。"""
    parts = [str(tool or ""), str(target or "")]
    parts.extend(_flatten(args or {}))
    return "\n".join(parts)


def method_of(args: Mapping[str, Any]) -> str:
    """HTTP 方法（大写，取不到按 GET）。"""
    value = _argstr(args or {}, METHOD_KEYS)
    return (value or "GET").strip().upper()


def is_shell_tool(tool: str) -> bool:
    low = str(tool or "").lower()
    if low in SHELL_TOOLS:
        return True
    return any(token in low for token in ("shell", "exec", "bash", "pwsh", "terminal"))


def is_http_tool(tool: str) -> bool:
    low = str(tool or "").lower()
    if low in HTTP_TOOLS:
        return True
    return low.startswith("http") or "http_request" in low


def is_write_tool(tool: str) -> bool:
    low = str(tool or "").lower()
    if low in WRITE_TOOLS:
        return True
    return any(token in low for token in ("write", "upload", "put_file", "apply_patch"))


def is_read_tool(tool: str) -> bool:
    low = str(tool or "").lower()
    return low in READ_TOOLS or low.startswith("read") or "file_read" in low


# --------------------------------------------------------------------- 规则
@dataclass(frozen=True)
class Reason:
    """一条命中理由：哪个规则、什么级别、为什么。"""

    code: str
    danger: str
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "danger": self.danger, "detail": self.detail}


MatcherFn = Callable[[str, Mapping[str, Any], str], "str | None"]


@dataclass(frozen=True)
class DangerRule:
    """一条可配置规则：``matcher`` 返回 detail（命中）或 None（不命中）。"""

    code: str
    danger: str
    matcher: MatcherFn
    description: str = ""

    def hit(self, tool: str, args: Mapping[str, Any], target: str) -> Reason | None:
        detail = self.matcher(tool, args, target)
        if not detail:
            return None
        return Reason(code=self.code, danger=self.danger, detail=detail)


@dataclass(frozen=True)
class Verdict:
    """一次判定的结果：级别 + 全部理由（人工看到的就是 reasons）。"""

    tool: str
    target: str
    danger: str
    reasons: tuple[Reason, ...] = ()

    @property
    def safe(self) -> bool:
        return self.danger == SAFE

    @property
    def dangerous(self) -> bool:
        return self.danger != SAFE

    @property
    def suspended(self) -> bool:
        """该级别是否需要挂起（high/critical）。"""
        return RANK.get(self.danger, 0) >= RANK[HIGH]

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(reason.code for reason in self.reasons)

    @property
    def primary(self) -> Reason | None:
        """级别最高的那条理由（同级取先命中）。"""
        best: Reason | None = None
        for reason in self.reasons:
            if best is None or RANK.get(reason.danger, 0) > RANK.get(best.danger, 0):
                best = reason
        return best

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "target": self.target,
            "danger": self.danger,
            "reasons": [reason.to_dict() for reason in self.reasons],
        }


# --------------------------------------------------------------------- 匹配器
def _match_shell_destructive(tool: str, args: Mapping[str, Any], target: str) -> str | None:
    text = surface(tool, args, target)
    for pattern, label in _DESTRUCTIVE:
        if re.search(pattern, text, re.I):
            return label
    return None


def _match_privesc(tool: str, args: Mapping[str, Any], target: str) -> str | None:
    text = surface(tool, args, target)
    for pattern, label in _PRIVESC:
        if re.search(pattern, text, re.I):
            return label
    return None


def _match_lateral(tool: str, args: Mapping[str, Any], target: str) -> str | None:
    text = surface(tool, args, target)
    for pattern, label in _LATERAL:
        if re.search(pattern, text, re.I):
            return label
    return None


def _match_cred_read(tool: str, args: Mapping[str, Any], target: str) -> str | None:
    if not (is_read_tool(tool) or is_shell_tool(tool) or tool == ""):
        return None
    text = surface(tool, args, target)
    for pattern, label in _CRED:
        if re.search(pattern, text, re.I):
            return label
    return None


def _match_http_destructive(tool: str, args: Mapping[str, Any], target: str) -> str | None:
    if not is_http_tool(tool):
        return None
    method = method_of(args)
    where = _argstr(args, ("url", "target", "host", "endpoint")) or target or "未指定目标"
    if method in ("DELETE", "PUT", "PATCH", "TRACE", "CONNECT"):
        return f"HTTP {method} 会修改或删除 {where} 的资源（不可自动回滚）"
    return None


def _match_file_write(tool: str, args: Mapping[str, Any], target: str) -> str | None:
    if not is_write_tool(tool):
        return None
    path = _argstr(args, PATH_KEYS) or target
    return f"写文件 {path or '（未指定路径）'}：落盘内容会覆盖/新增目标文件"


def _match_system_path(tool: str, args: Mapping[str, Any], target: str) -> str | None:
    if not (is_write_tool(tool) or is_shell_tool(tool)):
        return None
    path = _argstr(args, PATH_KEYS) or target
    if path and _SYSTEM_PATH.search(path.replace("\\", "\\")):
        return f"写入系统路径 {path}：可能破坏操作系统或服务可用性"
    if is_shell_tool(tool):
        text = surface(tool, args, target)
        redirect = re.search(r">\s*([^\s;&|]+)", text)
        if redirect and _SYSTEM_PATH.search(redirect.group(1)):
            return f"重定向覆盖系统路径 {redirect.group(1)}"
    return None


def _match_shell_mutation(tool: str, args: Mapping[str, Any], target: str) -> str | None:
    if not is_shell_tool(tool):
        return None
    text = _argstr(args, CMD_KEYS)
    hit = _MUTATION.search(text or "")
    if not hit:
        return None
    return f"shell 变更操作 {hit.group(1)}：会改变本地状态（可回滚）"


def _match_http_post(tool: str, args: Mapping[str, Any], target: str) -> str | None:
    if not is_http_tool(tool):
        return None
    if method_of(args) != "POST":
        return None
    where = _argstr(args, ("url", "target", "host", "endpoint")) or target or "未指定目标"
    return f"HTTP POST 提交到 {where}：可能创建/变更服务端状态"


#: 默认规则表（顺序即说明顺序；级别取最大，不取第一条）。
DEFAULT_RULES: tuple[DangerRule, ...] = (
    DangerRule("shell.destructive", CRITICAL, _match_shell_destructive,
               "破坏性 shell：rm -rf / mkfs / dd / shutdown / fork 炸弹"),
    DangerRule("shell.privesc", CRITICAL, _match_privesc,
               "提权：sudo / runas / UAC 绕过 / setuid"),
    DangerRule("lateral.move", CRITICAL, _match_lateral,
               "横向移动：ssh / wmi / psexec / impacket / 管理共享"),
    DangerRule("file.system_path", CRITICAL, _match_system_path,
               "写系统路径：Windows / System32 / /etc / /usr / /boot"),
    DangerRule("http.destructive_method", HIGH, _match_http_destructive,
               "HTTP DELETE / PUT / PATCH"),
    DangerRule("file.write", HIGH, _match_file_write, "写文件"),
    DangerRule("cred.read", HIGH, _match_cred_read, "读凭据"),
    DangerRule("shell.mutation", LOW, _match_shell_mutation, "shell 弱副作用"),
    DangerRule("http.post", LOW, _match_http_post, "HTTP POST"),
)

#: 规则码 → 中文说明（人工在环的详情页用）。
RULE_DESCRIPTIONS: dict[str, str] = {rule.code: rule.description for rule in DEFAULT_RULES}


# --------------------------------------------------------------------- 分类器
class DangerClassifier:
    """把 (工具, 参数, 目标) 判成 safe/low/high/critical。"""

    def __init__(
        self,
        rules: Iterable[DangerRule] | None = None,
        *,
        disabled: Iterable[str] | None = None,
        overrides: Mapping[str, str] | None = None,
        tool_floors: Mapping[str, str] | None = None,
    ) -> None:
        self.rules: tuple[DangerRule, ...] = tuple(DEFAULT_RULES if rules is None else rules)
        self.disabled: frozenset[str] = frozenset(disabled or ())
        #: 规则码 → 新级别（只改这一条的级别）
        self.overrides: dict[str, str] = dict(overrides or {})
        #: 工具名 / "*" → 最低级别（只能抬高）
        self.tool_floors: dict[str, str] = dict(tool_floors or {})

    # -- 配置 ------------------------------------------------------------
    def add_rule(self, rule: DangerRule) -> "DangerClassifier":
        """追加一条规则（返回自身，便于链式配置）。"""
        self.rules = self.rules + (rule,)
        return self

    def remove_rule(self, code: str) -> "DangerClassifier":
        self.rules = tuple(rule for rule in self.rules if rule.code != code)
        return self

    def set_override(self, code: str, danger: str) -> "DangerClassifier":
        if danger not in RANK:
            raise ValueError(f"未知级别 {danger!r}，可选 {SEVERITY_ORDER}")
        self.overrides[code] = danger
        return self

    def set_tool_floor(self, tool: str, danger: str) -> "DangerClassifier":
        if danger not in RANK:
            raise ValueError(f"未知级别 {danger!r}，可选 {SEVERITY_ORDER}")
        self.tool_floors[str(tool)] = danger
        return self

    def describe(self) -> list[dict[str, str]]:
        """规则清单（给前端/文档展示）。"""
        return [
            {"code": rule.code, "danger": self.overrides.get(rule.code, rule.danger),
             "description": rule.description,
             "disabled": rule.code in self.disabled}
            for rule in self.rules
        ]

    # -- 判定 ------------------------------------------------------------
    def classify(
        self,
        tool: str,
        args: Mapping[str, Any] | None = None,
        target: str = "",
    ) -> Verdict:
        tool = str(tool or "")
        args = args if isinstance(args, Mapping) else {}
        target = str(target or "")
        reasons: list[Reason] = []
        for rule in self.rules:
            if rule.code in self.disabled:
                continue
            reason = rule.hit(tool, args, target)
            if reason is None:
                continue
            level = self.overrides.get(rule.code, reason.danger)
            reasons.append(Reason(code=reason.code, danger=level, detail=reason.detail))
        danger = SAFE
        for reason in reasons:
            if RANK.get(reason.danger, 0) > RANK.get(danger, 0):
                danger = reason.danger
        floor = self.tool_floors.get(tool) or self.tool_floors.get("*")
        if floor and RANK.get(floor, 0) > RANK.get(danger, 0):
            danger = floor
            reasons.append(Reason(
                code="config.tool_floor",
                danger=floor,
                detail=f"配置把工具 {tool or '（空）'} 的最低风险抬到 {floor}",
            ))
        return Verdict(tool=tool, target=target, danger=danger, reasons=tuple(reasons))


def impact_summary(verdict: Verdict) -> str:
    """一句话写清"执行会发生什么"（挂起详情里的"预期影响"）。"""
    if not verdict.reasons:
        return "无破坏性影响：只读动作，不改目标状态"
    head = f"{verdict.danger.upper()} 风险，共 {len(verdict.reasons)} 条命中"
    body = "；".join(f"[{reason.code}] {reason.detail}" for reason in verdict.reasons)
    return f"{head}：{body}"


__all__ = [
    "CRITICAL",
    "CMD_KEYS",
    "DEFAULT_RULES",
    "DangerClassifier",
    "DangerRule",
    "HIGH",
    "HTTP_TOOLS",
    "LOW",
    "METHOD_KEYS",
    "PATH_KEYS",
    "RANK",
    "READ_TOOLS",
    "RULE_DESCRIPTIONS",
    "Reason",
    "SAFE",
    "SEVERITY_ORDER",
    "SHELL_TOOLS",
    "Verdict",
    "WRITE_TOOLS",
    "impact_summary",
    "is_http_tool",
    "is_read_tool",
    "is_shell_tool",
    "is_write_tool",
    "method_of",
    "surface",
]
