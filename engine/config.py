import os


class Config:
    """全局配置类，统一从环境变量读取，支持默认值"""

    def __init__(self):
        # RabbitMQ 配置
        self.rabbitmq_host = os.getenv("RABBITMQ_HOST", "localhost")
        self.rabbitmq_port = int(os.getenv("RABBITMQ_PORT", 5672))
        self.rabbitmq_user = os.getenv("RABBITMQ_USER", "guest")
        self.rabbitmq_password = os.getenv("RABBITMQ_PASSWORD", "guest")
        self.task_queue = os.getenv("TASK_QUEUE", "scan_task_queue")
        self.result_queue = os.getenv("RESULT_QUEUE", "scan_result_queue")

        # Redis 配置（用于幂等和缓存）
        self.redis_host = os.getenv("REDIS_HOST", "localhost")
        self.redis_port = int(os.getenv("REDIS_PORT", 6379))
        self.redis_db = int(os.getenv("REDIS_DB", 0))
        self.redis_password = os.getenv("REDIS_PASSWORD", None)

        # 引擎配置
        self.max_workers = int(os.getenv("MAX_WORKERS", 5))      # 最大并发扫描任务数
        self.plugin_dir = os.getenv("PLUGIN_DIR", "plugins")     # 插件目录名

        # 单任务超时（秒）。0 = 不限制：大任务（如一键扫描资产）耗时不可预估，
        # 由用户手动停止或引擎关停来结束任务，避免网络/目标响应慢导致任务被误杀。
        # 如需兜底可设置环境变量 TASK_TIMEOUT（秒），超时后引擎优雅停止并返回部分结果。
        self.task_timeout = float(os.getenv("TASK_TIMEOUT", "0"))

        # 幂等去重过期时间（秒），默认 1 小时
        self.idempotent_ttl = int(os.getenv("IDEMPOTENT_TTL", 3600))

        # 插件进程沙箱：单插件在独立子进程中执行（超时 kill + POSIX 资源阈值 + 熔断）。
        # sandbox_enabled=False 时回退为进程内执行（旧行为）。
        self.sandbox_enabled = os.getenv("SANDBOX_ENABLED", "true").lower() in ("1", "true", "yes")
        self.sandbox_plugin_timeout = float(os.getenv("SANDBOX_PLUGIN_TIMEOUT", "600"))
        # 插件内存上限（MB）：优先读 SANDBOX_MAX_MEMORY_MB，兼容旧变量 SANDBOX_MEMORY_LIMIT_MB。
        # POSIX 下由 plugin_worker 用 resource.setrlimit(RLIMIT_AS) 硬限制；
        # Windows 无 resource 模块，由父进程 PluginSandbox._monitor_memory 以 psutil
        # 轮询子进程 RSS（默认 1 秒采样），超过阈值即强制终止。
        self.sandbox_memory_limit_mb = int(
            os.getenv("SANDBOX_MAX_MEMORY_MB", os.getenv("SANDBOX_MEMORY_LIMIT_MB", "512"))
        )
        self.sandbox_cpu_seconds = int(os.getenv("SANDBOX_CPU_SECONDS", "900"))

        # ------------------------------------------------------------------
        # 沙箱子进程线程预算（S0：can't start new thread 修复）
        # ------------------------------------------------------------------
        # RLIMIT_AS 限制的是虚拟地址空间，不是 RSS：线程栈（默认 8MB/线程）和
        # glibc malloc arena（默认每线程最多预留 64MB）都会计入，导致 512MB 上限
        # 下第 6 个线程即抛 RuntimeError: can't start new thread。
        # 因此 worker 显式收窄线程栈，父进程注入 MALLOC_ARENA_MAX，worker 内
        # 默认线程池（aiohttp DNS 解析 / asyncio 子进程回收共用）显式限流。
        # 环境变量可覆盖；设为 0 表示禁用对应收敛项。
        self.sandbox_thread_stack_kb = int(os.getenv("SANDBOX_THREAD_STACK_KB", "1024"))
        self.sandbox_executor_workers = int(os.getenv("SANDBOX_EXECUTOR_WORKERS", "8"))
        self.sandbox_malloc_arena_max = int(os.getenv("SANDBOX_MALLOC_ARENA_MAX", "2"))

        # 引擎主进程默认线程池上限：asyncio.to_thread / run_in_executor 全引擎共享，
        # 容器内 os.cpu_count()=32 会让默认 ThreadPoolExecutor 扩容到 32 线程并常驻。
        self.engine_executor_workers = int(os.getenv("ENGINE_EXECUTOR_WORKERS", "16"))

        # AI 中台辅助研判（授权渗透 AI 增强）：AI 服务地址。
        # 为空字符串时 AI 辅助研判关闭（core/ai_assist.py 全部 fail-open，不影响扫描主流程）。
        # compose 部署注入 http://ai-platform:8100；宿主机直跑默认 http://127.0.0.1:8100。
        self.ai_service_url = os.getenv("AI_SERVICE_URL", "http://127.0.0.1:8100")

        # SSL/TLS 安全策略：默认严格校验证书（安全模式）。仅在授权测试环境
        # 显式设置 ALLOW_INSECURE_SSL=true 时降级（统一经 utils/ssl_policy.py，
        # 降级时记录 warning 审计日志）。生产环境必须保持默认关闭。
        self.allow_insecure_ssl = os.getenv("ALLOW_INSECURE_SSL", "false").lower() in ("1", "true", "yes")

        # ------------------------------------------------------------------
        # SSRF 引擎配置（DNS 回弹检测）
        # ------------------------------------------------------------------
        self.ssrf_dnslog_domain = os.getenv("SSRF_DNSLOG_DOMAIN", "")
        self.ssrf_dnslog_api_key = os.getenv("SSRF_DNSLOG_API_KEY", "")
        self.ssrf_dnslog_api_url = os.getenv(
            "SSRF_DNSLOG_API_URL",
            "http://dnslog.cn/api/getrecords"
        )
        self.ssrf_internal_scan = os.getenv("SSRF_INTERNAL_SCAN", "true").lower() in ("1", "true", "yes")
        self.ssrf_metadata_scan = os.getenv("SSRF_METADATA_SCAN", "true").lower() in ("1", "true", "yes")
        self.ssrf_protocol_scan = os.getenv("SSRF_PROTOCOL_SCAN", "true").lower() in ("1", "true", "yes")
        self.ssrf_dns_rebind_scan = os.getenv("SSRF_DNS_REBIND_SCAN", "true").lower() in ("1", "true", "yes")

        # ------------------------------------------------------------------
        # 命令执行引擎配置（DNS 外带检测）
        # ------------------------------------------------------------------
        # DNS 回弹域名，例如 xxx.dnslog.cn，为空表示未启用 DNS 外带检测
        self.cmd_dnslog_domain = os.getenv("CMD_DNSLOG_DOMAIN", "")
        # DNS 回弹平台 API Key（某些平台需要）
        self.cmd_dnslog_api_key = os.getenv("CMD_DNSLOG_API_KEY", "")
        # DNS 回弹查询 API 地址
        self.cmd_dnslog_api_url = os.getenv(
            "CMD_DNSLOG_API_URL",
            "http://dnslog.cn/api/getrecords"
        )
        # 回显检测开关
        self.cmd_echo_scan = os.getenv("CMD_ECHO_SCAN", "true").lower() in ("1", "true", "yes")
        # 时间盲注开关
        self.cmd_time_scan = os.getenv("CMD_TIME_SCAN", "true").lower() in ("1", "true", "yes")
        # DNS 外带开关
        self.cmd_dns_scan = os.getenv("CMD_DNS_SCAN", "true").lower() in ("1", "true", "yes")
        # 写文件验证开关
        self.cmd_write_scan = os.getenv("CMD_WRITE_SCAN", "true").lower() in ("1", "true", "yes")
        # WAF 绕过开关
        self.cmd_waf_bypass = os.getenv("CMD_WAF_BYPASS", "true").lower() in ("1", "true", "yes")

"""一次性写好RABBITMQ所有配置，以后无需修改"""
"""class Config 定义一个类，类名通常大写开头。
#__init__ 是构造方法，创建 Config 对象时自动调用。
#os.getenv("RABBITMQ_HOST", "localhost") 的意思是：先尝试从环境变量中读取 RABBITMQ_HOST 的值；
#如果该环境变量不存在，则使用默认值 "localhost"。
#这样就很灵活，本地开发不用设置环境变量，直接使用默认值；部署时可以通过环境变量覆盖，无需改代码。
#int(os.getenv("RABBITMQ_PORT", 5672)) 因为端口号需要是整数，而环境变量读出来是字符串，所以用 int() 转换。
#self.rabbitmq_host = ... 把读取的值保存到对象的属性里，方便后续通过 config.rabbitmq_host 访问。
#class 是 Python 中定义类的关键字。类可以理解为一个模板，用来创建对象。
#比如我们定义了一个 Config 类，之后就可以通过 Config() 来创建 Config 类的对象。
#__init__ 是类的构造方法。当你写 config = Config() 时，
#Python 会自动调用这个 __init__ 方法，执行里面的代码。它的主要作用是初始化对象的属性。
#self 是一个约定俗成的名字，代表“当前对象实例”。在类的内部，我们用 self 来访问属于这个对象的属性和方法。
#.是属性访问符。self.rabbitmq_host 表示“self 这个对象里的 rabbitmq_host 属性”。
#而 self.rabbitmq_host = ... 就是给这个属性赋值。
#在类的外部，我们也可以用 config.rabbitmq_host 来读取或修改它。
#self.rabbitmq_host、self.rabbitmq_port 等这些属性名都是我们根据含义自己起的。
# 只要符合 Python 命名规则（字母、数字、下划线，不能以数字开头），并且在整个项目中保持一致即可。
# 比如 rabbitmq_host 表示 RabbitMQ 的主机地址，task_queue 表示任务队列名。这些名字必须和后面其他模块引用的名字一致。
#os.getenv 接收两个参数：
#第一个参数是环境变量的名字，比如 "RABBITMQ_HOST"。
#第二个参数是默认值，当环境变量不存在时返回这个默认值。
#它的执行流程是：
#去操作系统的环境变量里找名字叫 RABBITMQ_HOST 的变量。
#如果找到了，就返回它的值。
#如果没找到，就返回你给的默认值 "localhost"。
#所以这行代码的意思是：尝试从环境变量读取 RabbitMQ 主机地址，如果没设置，就用本地 localhost。
#同理：
#int(os.getenv("RABBITMQ_PORT", 5672))：先读取环境变量 RABBITMQ_PORT，如果不存在就用字符串 "5672"，然后用 int() 把字符串转换成整数。
#这样我们在本地开发时不用设置环境变量，程序也能用默认值跑起来。部署到服务器时，可以在 Docker 或系统环境变量里设置这些值，程序会自动读取，而不需要改代码。"""