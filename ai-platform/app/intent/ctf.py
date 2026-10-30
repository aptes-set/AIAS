"""CTF playbooks: category-specific, executable test strategy.

Each technique is written as ``when -> actions -> success signal`` so the agent
can decide *whether* to use it, not blindly run a command list.  The playbooks
are deterministic domain knowledge; an LLM may enrich wording but never decides
the category on its own.
"""
from __future__ import annotations

from . import taxonomy

PLAYBOOKS: dict[str, dict] = {
    "web": {
        "summary": "Web 题的核心是找到输入进入危险汇点的路径，再用最小 payload 证明影响并拿 flag。",
        "first_steps": [
            "指纹与入口枚举：响应头、favicon hash、robots.txt、sitemap、常见备份/.git/.svn 泄露。",
            "把每个参数按语义分类（id/url/file/template/query），标出高价值汇点。",
            "确认回显/盲打通道：状态码、长度、报错、延时、外带（DNS/HTTP）。",
        ],
        "techniques": [
            {"name": "源码/备份泄露", "when": "有 .git、www.zip、backup、编辑器残留",
             "actions": ["拉取 .git 并用 git-dumper 还原", "检查 .DS_Store、*.swp、composer.lock"],
             "tools": ["git-dumper", "curl"], "success": "拿到源码/配置/密钥"},
            {"name": "SQL 注入", "when": "id/query/sort 等参数进入查询",
             "actions": ["单引号报错定位", "布尔真/假对照", "UNION 列数探测", "时间盲注兜底", "确认 DB 类型与权限"],
             "tools": ["sqlmap", "手工对照"], "success": "可读出 flag 表/文件/命令"},
            {"name": "SSTI", "when": "输入被模板渲染（{{}}、${}、<%= %>）",
             "actions": ["{{7*7}} 数学探测", "识别引擎（Jinja/Twig/Freemarker/Velocity）", "按引擎找 RCE 链"],
             "tools": ["tplmap", "手工"], "success": "表达式求值/命令回显"},
            {"name": "文件包含 / 路径穿越", "when": "page/file/path 参数",
             "actions": ["../../etc/passwd", "php://filter 读源码", "日志/临时文件包含", "伪协议链"],
             "tools": ["curl", "php filters"], "success": "读到源码/flag/凭据"},
            {"name": "文件上传", "when": "存在上传点",
             "actions": ["MIME/后缀/魔术字节绕过", "解析漏洞（Apache/Nginx）", ".htaccess/user.ini", "竞争上传"],
             "tools": ["curl", "burp"], "success": "上传可执行文件并访问"},
            {"name": "认证/令牌", "when": "JWT/OAuth/会话",
             "actions": ["alg=none、RS→HS 混淆、弱密钥爆破", "jku/x5u 注入", "OAuth redirect_uri 绕过", "会话固定/越权"],
             "tools": ["jwt_tool", "hashcat"], "success": "伪造管理员令牌"},
            {"name": "反序列化", "when": "cookie/参数出现序列化串或 Java 组件",
             "actions": ["识别 gadget（ysoserial/phpggc）", "构造只读探测链", "确认回连"],
             "tools": ["ysoserial", "phpggc"], "success": "命令执行/回连"},
            {"name": "业务逻辑", "when": "金额/数量/状态/优惠券可改",
             "actions": ["负数/小数/溢出", "并发重复兑换", "状态机跳步", "越权对象引用"],
             "tools": ["自研并发脚本"], "success": "0 元下单/重复领取/越权数据"},
            {"name": "SSRF", "when": "url/callback/webhook 参数",
             "actions": ["回连确认", "内网端口扫描", "云元数据", "协议走私"],
             "tools": ["interactsh", "curl"], "success": "服务端请求到受控/内网"},
            {"name": "框架/组件 CVE", "when": "指纹命中已知版本",
             "actions": ["版本→CVE 匹配", "只用只读 PoC 验证", "确认补丁状态"],
             "tools": ["nuclei", "CVE 库"], "success": "版本可利用性确认"},
        ],
        "flag_locations": ["/flag、/flag.txt、环境变量 FLAG", "数据库 flag 表", "源码注释/配置文件",
                           "命令执行后 find / -name '*flag*'"],
        "pitfalls": ["WAF 会拦关键字，先测编码/分块/大小写", "盲注注意 sleep 上限与请求频率",
                     "不要用破坏性 payload（drop/写文件）除非题目允许"],
    },
    "crypto": {
        "summary": "密码题先识别数学结构，再选攻击；能分解/能格约减/能复用密钥时不要硬爆破。",
        "first_steps": ["整理已知量（n,e,c,p,q,hint）", "识别编码层级（base64/hex/摩斯）",
                        "判断是经典密码、RSA、AES 还是哈希长度扩展"],
        "techniques": [
            {"name": "RSA 小指数/低加密指数", "when": "e=3 且 m^e < n", "actions": ["直接开 e 次方", "Coppersmith 短填充"],
             "tools": ["python", "sage"], "success": "解出 m"},
            {"name": "RSA 共模/共因子", "when": "多组 n 共用 p 或同 m 不同 e", "actions": ["gcd 分解", "扩展欧几里得"],
             "tools": ["python"], "success": "分解 n"},
            {"name": "RSA 小 q/Wiener", "when": "d 很小或 q 很小", "actions": ["连分数逼近 e/n", "试除小素数"],
             "tools": ["RsaCtfTool"], "success": "恢复私钥"},
            {"name": "AES 模式误用", "when": "ECB/CBC 可控", "actions": ["ECB 字节翻转/块重排", "CBC bit-flipping", "padding oracle"],
             "tools": ["python"], "success": "伪造明文/泄露明文"},
            {"name": "XOR/流密码复用", "when": "同密钥多次加密", "actions": ["密文异或消 key", "crib-dragging"],
             "tools": ["python"], "success": "恢复明文"},
            {"name": "哈希长度扩展", "when": "MAC = H(secret||msg)", "actions": ["hashpump 构造"],
             "tools": ["hashpump"], "success": "伪造合法 MAC"},
            {"name": "经典密码", "when": "字母频率/移位特征", "actions": ["频率分析", "维吉尼亚/凯撒/仿射", "栅栏/培根"],
             "tools": ["CyberChef", "python"], "success": "可读明文"},
        ],
        "flag_locations": ["解密结果", "私钥恢复后的明文", "题目服务返回"],
        "pitfalls": ["先验证 n 是否可分解再写脚本", "注意字节/整数转换与 padding"],
    },
    "pwn": {
        "summary": "Pwn 先定保护与漏洞类型，再算偏移；能泄露就泄露，能 ROP 就不硬写 shellcode。",
        "first_steps": ["checksec（NX/PIE/Canary/RELRO）", "file/strings/ldd 确认架构与 libc",
                        "定位输入点与崩溃偏移（cyclic）"],
        "techniques": [
            {"name": "栈溢出 ret2text/ret2libc", "when": "无 canary 且可控制返回地址",
             "actions": ["cyclic 求偏移", "泄露 libc 基址", "构造 ROP 链", "one_gadget 兜底"],
             "tools": ["pwntools", "ROPgadget", "one_gadget"], "success": "getshell/读 flag"},
            {"name": "格式化字符串", "when": "printf(user_input)", "actions": ["定位参数偏移", "%n 任意写", "改 GOT/返回地址"],
             "tools": ["pwntools fmtstr"], "success": "任意地址写"},
            {"name": "堆利用", "when": "malloc/free 可控", "actions": ["UAF/double free", "tcache poisoning", "House of 系列"],
             "tools": ["pwntools", "patchelf"], "success": "任意写/执行"},
            {"name": "Canary 绕过", "when": "有 canary", "actions": ["泄露 canary", "fork 爆破", "覆盖 TLS"],
             "tools": ["pwntools"], "success": "绕过保护"},
            {"name": "PIE 绕过", "when": "PIE 开启", "actions": ["部分覆盖低字节", "泄露代码地址"],
             "tools": ["pwntools"], "success": "定位 gadget"},
        ],
        "flag_locations": ["/flag", "读取 flag 的函数", "shell 后 cat flag"],
        "pitfalls": ["本地 libc 与远程不一致时用 leak 定版本", "注意栈对齐（ret gadget）"],
    },
    "reverse": {
        "summary": "逆向先跑起来再看逻辑；静态找校验，动态改分支，最后还原算法或直接 patch。",
        "first_steps": ["file/binwalk 识别格式", "strings 找提示/flag 格式", "跑起来观察输入输出"],
        "techniques": [
            {"name": "静态反编译", "when": "无壳/可识别架构", "actions": ["IDA/Ghidra 定位 main 与校验函数", "还原算法"],
             "tools": ["IDA", "Ghidra"], "success": "写出 keygen 或找到明文比较"},
            {"name": "动态调试", "when": "分支复杂/反调试", "actions": ["断点看寄存器", "改 ZF/跳转", "dump 解密后内存"],
             "tools": ["x64dbg", "gdb"], "success": "绕过校验/拿到明文"},
            {"name": "Python/Java 逆向", "when": ".pyc/.class/.jar", "actions": ["uncompyle6/jadx", "反混淆"],
             "tools": ["uncompyle6", "jadx"], "success": "还原源码"},
            {"name": "脱壳/反混淆", "when": "加壳/控制流平坦化", "actions": ["ESP 定律/内存 dump", "符号执行"],
             "tools": ["upx", "angr"], "success": "还原可读逻辑"},
        ],
        "flag_locations": ["硬编码字符串", "解密后的内存", "校验通过后的输出"],
        "pitfalls": ["先确认是否 UPX", "注意反调试与时间校验"],
    },
    "misc": {
        "summary": "杂项先 file/binwalk 定性，再按载体（图片/音频/压缩包/流量/编码）选工具。",
        "first_steps": ["file、binwalk、exiftool", "strings 找 flag 格式", "检查文件尾附加数据"],
        "techniques": [
            {"name": "图片隐写", "when": "png/jpg", "actions": ["zsteg/steghide", "LSB/通道分析", "CRC 校验修复"],
             "tools": ["zsteg", "steghide", "stegsolve"], "success": "提取隐藏数据"},
            {"name": "压缩包", "when": "zip/rar", "actions": ["伪加密", "已知明文攻击", "CRC 碰撞", "弱口令"],
             "tools": ["zip2john", "bkcrack"], "success": "解出文件"},
            {"name": "流量分析", "when": "pcap", "actions": ["协议分层统计", "导出对象", "追 TCP 流", "DNS/HTTP 提取"],
             "tools": ["tshark", "Wireshark"], "success": "提取传输的 flag/文件"},
            {"name": "编码/杂项", "when": "文本异常", "actions": ["base 系列/摩斯/二维码/盲水印", "频谱图"],
             "tools": ["CyberChef", "Audacity"], "success": "解码出明文"},
        ],
        "flag_locations": ["文件附加数据", "图片像素/元数据", "流量对象", "音频频谱"],
        "pitfalls": ["先备份原文件", "注意多级编码"],
    },
    "forensics": {
        "summary": "取证题按时间线与载体组织证据，先保全再分析。",
        "first_steps": ["确认镜像类型（磁盘/内存/流量/日志）", "计算哈希固定证据", "建立时间线"],
        "techniques": [
            {"name": "磁盘取证", "when": "dd/E01", "actions": ["分区恢复", "文件雕刻", "注册表/浏览器历史"],
             "tools": ["Autopsy", "photorec"], "success": "找到目标文件/账号"},
            {"name": "内存取证", "when": "mem/vmem", "actions": ["进程/网络/凭据", "Volatility 插件"],
             "tools": ["Volatility"], "success": "提取进程/密钥"},
            {"name": "日志/流量", "when": "evtx/pcap", "actions": ["IOC 提取", "时间线关联", "会话还原"],
             "tools": ["tshark", "jq"], "success": "还原攻击链"},
        ],
        "flag_locations": ["被删除文件", "内存字符串", "日志字段"],
        "pitfalls": ["只读挂载，避免污染证据"],
    },
    "blockchain": {
        "summary": "合约题先看源码与存储布局，再构造交易复现重入/权限/整数问题。",
        "first_steps": ["读合约源码与 ABI", "看 owner/权限/fallback", "在本地 fork 复现"],
        "techniques": [
            {"name": "重入", "when": "外部调用先转账后改状态", "actions": ["构造攻击合约", "递归提款"],
             "tools": ["foundry", "hardhat"], "success": "耗尽合约余额"},
            {"name": "权限/初始化", "when": "initialize/owner 可被抢", "actions": ["抢初始化", "调用特权函数"],
             "tools": ["cast"], "success": "获得 owner"},
            {"name": "存储/代理", "when": "代理合约", "actions": ["读 slot", "碰撞存储布局"],
             "tools": ["cast storage"], "success": "篡改关键状态"},
        ],
        "flag_locations": ["合约余额", "owner 后读取的 flag", "事件日志"],
        "pitfalls": ["注意 chainId/手续费", "本地 fork 再打真实网"],
    },
}


def classify_ctf(text: str) -> dict:
    """Score CTF categories from keywords and artifact hints."""
    low = text.lower()
    scores: dict[str, int] = {}
    signals: list[str] = []
    for cat, words in taxonomy.CTF_KEYWORDS.items():
        hit = [w for w in words if w in low]
        if hit:
            scores[cat] = scores.get(cat, 0) + len(hit) * 2
            signals.extend(hit[:3])
    # artifact hints
    if taxonomy.BINARY_RE.search(text) or ".elf" in low:
        scores["pwn"] = scores.get("pwn", 0) + 4
    if taxonomy.PCAP_RE.search(text):
        scores["misc"] = scores.get("misc", 0) + 4
        scores["forensics"] = scores.get("forensics", 0) + 3
    if ".pyc" in low or ".apk" in low or ".class" in low:
        scores["reverse"] = scores.get("reverse", 0) + 4
    if any(k in low for k in ("rsa", "e=", "n=", "c=", "模数", "公钥")):
        scores["crypto"] = scores.get("crypto", 0) + 4
    if any(k in low for k in ("http://", "https://", "登录", "参数", "注入")):
        scores["web"] = scores.get("web", 0) + 3
    if not scores:
        return {"category": "unknown", "confidence": 0, "scores": {}, "signals": []}
    best = max(scores, key=scores.get)
    total = sum(scores.values()) or 1
    confidence = min(96, 45 + int(55 * scores[best] / total))
    return {"category": best, "confidence": confidence,
            "scores": dict(sorted(scores.items(), key=lambda kv: -kv[1])),
            "signals": sorted(set(signals))[:12]}


def playbook(category: str) -> dict:
    return PLAYBOOKS.get(category) or PLAYBOOKS["web"]
