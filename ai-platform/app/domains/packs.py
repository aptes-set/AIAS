"""P5 域包注册表：16 个领域的能力清单/工具/目标/实验室要求。

域包是**声明式**的：它不凭空增加工具，只把已有工具、原语、目标与 lab 要求
绑定到领域，供 API/UI/编排器按 domain 过滤。缺工具时 `gaps` 明确列出，不静默。
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DomainPack:
    id: str
    label: str
    summary: str
    tools: tuple[str, ...]
    external_tools: tuple[str, ...]
    primitives: tuple[str, ...]
    goals: tuple[str, ...]
    lab_requirements: tuple[str, ...]
    gaps: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict:
        return {
            "id": self.id, "label": self.label, "summary": self.summary,
            "tools": list(self.tools),
            "external_tools": list(self.external_tools),
            "primitives": list(self.primitives),
            "goals": list(self.goals),
            "lab_requirements": list(self.lab_requirements),
            "gaps": list(self.gaps),
            "lab_count": len(self.lab_requirements),
        }


def _pack(id_: str, label: str, summary: str, tools: str, primitives: str,
          goals: str, labs: str, *, external: str = "", gaps: str = "") -> DomainPack:
    split = lambda value: tuple(x.strip() for x in value.split(",") if x.strip())
    return DomainPack(id_, label, summary, split(tools), split(external),
                      split(primitives), split(goals), split(labs), split(gaps))


DOMAIN_PACKS: tuple[DomainPack, ...] = (
    _pack(
        "web", "Web 应用",
        "注入/客户端/请求层/认证/授权/业务/供应链",
        "crawl_website,http_request,raw_http,sqlmap_scan,nuclei_scan,browser_capture,"
        "js_extract_apis,mutate_compare,decode_jwt,regex_search,json_query,url_decode,"
        "cors_check,security_headers_check,http_methods_check,open_redirect_check",
        "can_control_input,can_ssrf,has_session,has_vuln,can_read_file",
        "proof,shell,data,report",
        "sqli-lab,xss-lab,ssrf-lab,idor-lab,upload-lab",
        gaps="DOM XSS 执行验证、请求走私差分、GraphQL/gRPC 专用工具",
    ),
    _pack(
        "api", "API / GraphQL",
        "REST/GraphQL/WebSocket、mass assignment、限流、对象级授权",
        "http_request,raw_http,js_extract_apis,infer_state_machine,session_create,"
        "session_switch,mutate_compare,json_query,search_knowledge",
        "can_control_input,has_session,has_data,can_reach,can_ssrf",
        "data,proof,assess,report",
        "rest-lab,graphql-lab,ws-lab,mass-assignment-lab,rate-limit-lab",
        gaps="GraphQL introspection、WebSocket/gRPC 客户端",
    ),
    _pack(
        "cloud", "云平台",
        "AWS/Azure/GCP IAM、STS、S3、Lambda、元数据",
        "sandbox_http,http_request,raw_http,protocol_probe,credential_use,"
        "analyze_dataflow,regex_search,cve_normalize,"
        "s3_bucket_check,k8s_api_check,registry_check,iac_scan",
        "can_ssrf,has_credential,has_session,can_reach,has_data",
        "data,proof,report",
        "s3-read-lab,metadata-lab,iam-policy-lab,sts-lab,lambda-enum-lab",
        external="aws,az,gcloud",
        gaps="真实云 API 签名/枚举工具未接；只读枚举为主",
    ),
    _pack(
        "container", "容器 / K8s",
        "RBAC、SA、kubelet、etcd、网络策略、逃逸可行性",
        "protocol_probe,raw_http,sandbox_http,execute_code,hash_text,search_knowledge,"
        "k8s_api_check,registry_check,iac_scan",
        "can_reach,has_credential,can_exec_cmd,can_read_file",
        "data,proof,report",
        "k8s-rbac-lab,kubelet-lab,etcd-lab,escape-lab,network-policy-lab",
        external="kubectl,kube-bench,trivy",
        gaps="逃逸只做可行性判定，不真逃",
    ),
    _pack(
        "network", "网络 / 基础设施",
        "端口/协议/隧道/代理/DNS/TLS/邮件网关",
        "protocol_probe,raw_http,sandbox_http,nuclei_scan,nikto_scan,regex_search,"
        "dns_lookup,tls_cert_info,port_scan",
        "can_reach,can_control_input,has_vuln,has_credential",
        "proof,data,report",
        "nmap-lab,smb-lab,rdp-lab,tls-lab,mail-spf-lab",
        external="nmap,masscan,dig",
        gaps="raw socket 默认出不去；需 P5 显式例外",
    ),
    _pack(
        "ad", "AD / 内网",
        "Kerberos、LDAP、ACL、委派、ADCS、横向",
        "protocol_probe,credential_use,session_create,session_switch,http_request,search_knowledge,"
        "ldap_filter_check,adcs_web_check,ldap_search",
        "has_credential,has_session,can_exec_cmd,can_read_file",
        "data,shell,persistence,report",
        "kerberoast-lab,asrep-lab,acl-lab,adcs-lab,lateral-lab",
        external="impacket,bloodhound,certipy",
        gaps="未做真实域控 lab；工具多为外部二进制",
    ),
    _pack(
        "endpoint", "终端 / 扩展",
        "Windows/Linux 本地、浏览器扩展、客户端",
        "execute_code,sandbox_http,raw_http,hash_text,regex_search,analyze_js,"
        "windows_persistence_scan,linux_persistence_scan,endpoint_file_scan",
        "can_exec_cmd,can_read_file,has_credential,has_session",
        "shell,data,report",
        "windows-local-lab,linux-local-lab,extension-lab,client-lab,persistence-lab",
        external="sysinternals,autoruns",
        gaps="缺 EDR 对抗/内存取证专用工具",
    ),
    _pack(
        "binary", "二进制 / 逆向",
        "栈/堆、格式化串、反编译、补丁差分",
        "execute_code,hash_text,decode_base64,regex_search,extract_urls,sandbox_http,"
        "file_type,hash_file,strings_extract,elf_info,pe_info",
        "can_exec_cmd,can_read_file,has_vuln",
        "shell,proof,report",
        "stack-lab,heap-lab,format-string-lab,patchdiff-lab,anti-debug-lab",
        external="gdb,radare2,ghidra",
        gaps="无自动化漏洞利用生成；依赖沙箱内手工/LLM",
    ),
    _pack(
        "crypto", "密码学",
        "JWT、弱算法、ECB、固定 IV、密钥泄露",
        "analyze_crypto,decode_base64,encode_base64,hash_text,decode_jwt,regex_search,url_decode,"
        "jwt_analyze,hash_identify,caesar_bruteforce,xor_bruteforce,frequency_analysis",
        "has_secret,has_session,can_read_file",
        "data,proof,report",
        "jwt-none-lab,ecb-lab,fixed-iv-lab,weak-hash-lab,key-leak-lab",
        external="hashcat,john",
        gaps="无在线爆破调度；只做离线分析",
    ),
    _pack(
        "forensics", "取证",
        "流量、日志、磁盘、内存、时间线",
        "decode_base64,extract_urls,regex_search,hash_text,diff_text,decode_html,json_query,"
        "pcap_summary,ioc_extract,zip_list,log_timeline",
        "has_data,can_read_file,has_credential",
        "data,report,proof",
        "pcap-lab,log-lab,disk-lab,memory-lab,timeline-lab",
        external="tshark,volatility,strings",
        gaps="缺 pcap/内存镜像解析工具链",
    ),
    _pack(
        "ics", "ICS / RF / 遗留",
        "Modbus、S7、BACnet、RF、老协议",
        "protocol_probe,raw_http,sandbox_http,search_knowledge,nuclei_scan,"
        "modbus_read,modbus_parse",
        "can_reach,can_control_input,has_vuln",
        "proof,assess,report",
        "modbus-lab,s7-lab,bacnet-lab,rf-lab,legacy-lab",
        external="nmap NSE,modbus-cli",
        gaps="无 ICS 专用协议客户端；raw socket 受限",
    ),
    _pack(
        "social", "社工 / OSINT",
        "授权演练、公开信息、钓鱼方案（不采集不必要 PII）",
        "search_knowledge,extract_urls,regex_search,http_request,analyze_psychology",
        "has_data,can_control_input",
        "assess,report",
        "osint-lab,phishing-plan-lab,pretext-lab,pii-minimize-lab,report-lab",
        external="theHarvester,maltego",
        gaps="默认只做 OSINT + 方案，不主动钓鱼",
    ),
    _pack(
        "web3", "Web3 / 区块链",
        "合约、RPC、签名、重放",
        "execute_code,sandbox_http,raw_http,hash_text,decode_base64,solidity_scan,web3_rpc",
        "has_credential,can_exec_cmd,has_data",
        "data,proof,report",
        "solidity-lab,rpc-lab,replay-lab,signature-lab,defi-lab",
        external="cast,slither",
        gaps="无链上节点/RPC 连接器",
    ),
    _pack(
        "privacy", "隐私 / 合规",
        "PII 最小化、报告遮蔽、数据流",
        "regex_search,extract_urls,hash_text,diff_text,search_knowledge,privacy_text_scan,privacy_file_scan",
        "has_data,can_read_file",
        "assess,report",
        "pii-detect-lab,redaction-lab,dataflow-lab,consent-lab,retention-lab",
        gaps="无自动 PII 分类器；依赖规则",
    ),
    _pack(
        "ctf", "CTF",
        "Web/Crypto/Pwn/Reverse/Misc/Forensics/Blockchain",
        "browser_capture,fetch_js_content,analyze_crypto,execute_code,http_request,"
        "decode_jwt,decode_base64,hash_text,regex_search,analyze_js",
        "can_control_input,can_read_file,has_secret,has_session,can_exec_cmd",
        "flag,shell,proof,data",
        "ctf-web-lab,ctf-crypto-lab,ctf-pwn-lab,ctf-rev-lab,ctf-misc-lab",
        external="gdb,radare2,z3",
        gaps="附件自动分发、平台登录/提交未做（P7）",
    ),
    _pack(
        "ops", "运维 / 发布",
        "CI/CD、配置、日志、供应链、制品",
        "execute_code,sandbox_http,hash_text,diff_text,search_knowledge",
        "has_credential,can_read_file,has_vuln",
        "assess,report",
        "ci-lab,secrets-lab,artifact-lab,config-lab,log-lab",
        external="trivy,syft,cosign",
        gaps="只读审计；不投毒",
    ),
)

PACKS_BY_ID = {pack.id: pack for pack in DOMAIN_PACKS}


def get_pack(domain: str) -> DomainPack | None:
    return PACKS_BY_ID.get((domain or "").strip().lower())


def validate() -> list[str]:
    """结构校验：16 个、id 唯一、每个 ≥5 个 lab、内部工具必须存在。"""
    from app.agent.executor import TOOL_NAMES

    errors: list[str] = []
    if len(DOMAIN_PACKS) != 16:
        errors.append(f"expected 16 packs, got {len(DOMAIN_PACKS)}")
    if len(PACKS_BY_ID) != len(DOMAIN_PACKS):
        errors.append("duplicate pack id")
    for pack in DOMAIN_PACKS:
        if len(pack.lab_requirements) < 5:
            errors.append(f"{pack.id}: fewer than 5 lab requirements")
        missing = [tool for tool in pack.tools if tool not in TOOL_NAMES]
        if missing:
            errors.append(f"{pack.id}: unknown tools {missing}")
    return errors
