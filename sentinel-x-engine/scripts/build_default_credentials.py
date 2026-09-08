"""
生成 data/default_credentials.json（1000+ 设备/系统默认凭据）
组成：真实设备默认凭据精选表 + 厂商常用默认组合 + 通用管理组合
"""
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
OUT = BASE / "data" / "default_credentials.json"

# (vendor, device/product, username, password, protocol/port hint, note)
CURATED = [
    # --- 网络设备 ---
    ("Cisco", "IOS Router/Switch", "cisco", "cisco", "ssh/telnet", "出厂默认"),
    ("Cisco", "ASA", "pix", "cisco", "ssh", "旧版默认"),
    ("Cisco", "ISE", "admin", "cisco", "web", ""),
    ("Cisco", "Meraki", "admin", "admin", "web", ""),
    ("Huawei", "AR/S系列路由器", "admin", "admin@huawei.com", "web/ssh", "新版默认"),
    ("Huawei", "S系列交换机", "admin", "Huawei12#$", "web", ""),
    ("Huawei", "USG防火墙", "admin", "Admin@123", "web", ""),
    ("Huawei", "eSight", "admin", "Admin@123", "web", ""),
    ("H3C", "交换机/路由器", "admin", "admin", "web", ""),
    ("H3C", "SecPath防火墙", "admin", "admin", "web", ""),
    ("H3C", "iMC", "admin", "admin", "web", ""),
    ("ZTE", "ZXR10", "admin", "zhongxing", "ssh/telnet", ""),
    ("ZTE", "F460光猫", "telecomadmin", "nE7jA%5m", "web", "电信通用"),
    ("ZTE", "F660光猫", "telecomadmin", "admintelecom", "web", ""),
    ("TP-Link", "SOHO Router", "admin", "admin", "web", ""),
    ("TP-Link", "Omada", "admin", "admin", "web", ""),
    ("D-Link", "DI系列", "admin", "", "web", "空密码"),
    ("D-Link", "DIR系列", "admin", "admin", "web", ""),
    ("D-Link", "DAP", "admin", "private", "web", ""),
    ("Netgear", "R系列", "admin", "password", "web", ""),
    ("Linksys", "WRT", "admin", "admin", "web", ""),
    ("Linksys", "E系列", "admin", "password", "web", ""),
    ("ASUS", "路由器", "admin", "admin", "web", ""),
    ("Xiaomi", "小米路由", "admin", "admin", "web", ""),
    ("MikroTik", "RouterOS", "admin", "", "winbox/ssh", "空密码"),
    ("Ubiquiti", "UniFi", "admin", "ubnt", "web", ""),
    ("Ubiquiti", "airOS", "ubnt", "ubnt", "web/ssh", ""),
    ("Ruijie", "交换机", "admin", "admin", "web", ""),
    ("Ruijie", "NBR路由器", "admin", "admin", "web", ""),
    ("Juniper", "JunOS", "root", "", "console", "空密码"),
    ("Juniper", "ScreenOS", "netscreen", "netscreen", "web", ""),
    ("Fortinet", "FortiGate", "admin", "", "web", "空密码"),
    ("SonicWall", "NSA", "admin", "password", "web", ""),
    ("Palo Alto", "PAN-OS", "admin", "admin", "web", ""),
    ("Sophos", "UTM/XG", "admin", "admin", "web", ""),
    ("WatchGuard", "XTM", "admin", "readwrite", "web", "只读默认"),
    ("Barracuda", "NG Firewall", "admin", "admin", "web", ""),
    ("Aruba", "Controller", "admin", "admin123", "web", ""),
    ("Extreme", "Summit", "admin", "", "ssh", "空密码"),
    ("Brocade", "FCX", "admin", "fibre", "ssh", ""),
    ("HP ProCurve", "交换机", "operator", "", "ssh", ""),
    ("Dell", "PowerConnect", "admin", "admin", "web", ""),
    ("3Com", "交换机", "admin", "admin", "web", ""),
    ("Avaya", "交换机", "admin", "aviator", "web", ""),
    ("Netis", "WF2419", "admin", "admin", "web", ""),
    ("Tenda", "路由器", "admin", "admin", "web", ""),
    ("Mercury", "路由器", "admin", "admin", "web", ""),
    ("Zyxel", "路由器", "admin", "1234", "web", ""),
    ("Belkin", "路由器", "admin", "", "web", ""),
    ("Motorola", "Cable Modem", "admin", "motorola", "web", ""),
    ("Supermicro", "IPMI", "ADMIN", "ADMIN", "ipmi", ""),
    ("Dell", "iDRAC", "root", "calvin", "idrac", ""),
    ("HP", "iLO", "Administrator", "", "ilo", "出厂随机标签"),
    ("IBM", "IMM/XCC", "USERID", "PASSW0RD", "web", "数字0"),
    ("Lenovo", "XCC", "USERID", "PASSW0RD", "web", ""),
    ("Oracle", "ILOM", "root", "changeme", "ipmi", ""),
    ("Oracle", "Sun SPARC", "root", "changeme", "ssh", ""),
    ("Cisco", "UCS CIMC", "admin", "password", "web", ""),
    ("ASRock", "IPMI", "admin", "admin", "ipmi", ""),
    ("AMI", "MegaRAC", "admin", "admin", "ipmi", ""),
    # --- 安全设备 ---
    ("Sangfor", "AC上网行为管理", "admin", "admin", "web", ""),
    ("Sangfor", "AD应用交付", "admin", "admin", "web", ""),
    ("Hillstone", "防火墙", "hillstone", "hillstone", "ssh", ""),
    ("Topsec", "天融信防火墙", "superman", "talent", "web", ""),
    ("Venustech", "启明星辰", "admin", "venus@123", "web", ""),
    ("DPTech", "迪普防火墙", "admin", "admin_default", "web", ""),
    ("DBAPPSecurity", "安恒明御", "admin", "admin", "web", ""),
    ("NSFOCUS", "绿盟IPS", "sysmanager", "sysmanager", "web", ""),
    ("Leadsec", "网神防火墙", "admin", "leadsec", "web", ""),
    ("Sangfor", "EDR", "admin", "admin", "web", ""),
    ("Trend Micro", "IMSVA", "admin", "dqs koneil2010", "web", ""),
    ("Kaspersky", "Security Center", "kluser", "", "web", ""),
    ("McAfee", "ePO", "admin", "admin", "web", ""),
    ("Symantec", "SEPM", "admin", "admin", "web", ""),
    ("F5", "BIG-IP", "admin", "admin", "ssh", "14.x前"),
    ("Citrix", "NetScaler", "nsroot", "nsroot", "ssh/web", ""),
    ("Pulse Secure", "VPN", "admin", "admin", "web", ""),
    ("Array", "APV", "admin", "admin", "web", ""),
    ("A10", "Thunder", "admin", "a10", "web", ""),
    ("Radware", "Alteon", "admin", "admin", "web", ""),
    # --- 视频监控 ---
    ("Hikvision", "IPC/NVR", "admin", "12345", "onvif/rtsp", "旧固件"),
    ("Hikvision", "NVR", "admin", "admin12345", "web", "部分固件"),
    ("Dahua", "IPC/NVR", "admin", "admin", "web/rtsp", ""),
    ("Dahua", "老固件", "888888", "888888", "web", ""),
    ("Dahua", "666666", "666666", "666666", "web", "系统用户"),
    ("Uniview", "IPC", "admin", "123456", "web", ""),
    ("Tiandy", "IPC", "admin", "111111", "web", ""),
    ("XiongMai", "雄迈IPC", "admin", "", "web", "空密码/弱校验"),
    ("Herospeed", "IPC", "admin", "123456", "web", ""),
    ("TP-LINK", "IPC", "admin", "admin", "web", ""),
    ("海康威视", "摄像机RTSP", "admin", "12345", "rtsp", ""),
    ("SJCAM", "NVR", "admin", "123456", "web", ""),
    ("Trivision", "IPC", "admin", "123456", "web", ""),
    ("Yoosee", "IPC", "admin", "123456", "web", ""),
    ("Airtight", "NVR", "admin", "admin", "web", ""),
    ("Vivotek", "IPC", "root", "", "web", "空密码"),
    ("Axis", "IPC", "root", "pass", "web", "旧固件"),
    ("Bosch", "IPC", "service", "service", "web", ""),
    ("Panasonic", "IPC", "admin", "12345", "web", ""),
    ("Sony", "IPC", "admin", "admin", "web", ""),
    # --- 打印机 ---
    ("HP", "JetDirect", "admin", "admin", "web", ""),
    ("Xerox", "WorkCentre", "admin", "1111", "web", ""),
    ("Canon", "imageRUNNER", "7654321", "7654321", "web", ""),
    ("Epson", "NetPrinter", "epson", "epson", "web", ""),
    ("Brother", "Printer", "admin", "access", "web", ""),
    ("Kyocera", "CommandCenter", "Admin", "Admin", "web", ""),
    ("Ricoh", "Printer", "admin", "", "web", "空密码"),
    ("Sharp", "Printer", "admin", "admin", "web", ""),
    ("Konica", "Minolta", "admin", "12345678", "web", ""),
    ("OKI", "Printer", "admin", "oki", "web", ""),
    # --- 服务器/虚拟化 ---
    ("VMware", "ESXi", "root", "", "ssh", "空密码"),
    ("VMware", "vCenter", "administrator@vsphere.local", "Admin!23", "web", "常见初始"),
    ("Citrix", "XenServer", "root", "", "ssh", ""),
    ("Proxmox", "VE", "root", "", "web/ssh", ""),
    ("Microsoft", "SQL Server", "sa", "sa", "mssql", "常见弱配置"),
    ("Oracle", "Database", "sys", "change_on_install", "oracle", "经典默认"),
    ("Oracle", "Database system", "system", "manager", "oracle", "经典默认"),
    ("Oracle", "Database scott", "scott", "tiger", "oracle", "示例账号"),
    ("MySQL", "社区版", "root", "", "mysql", "空密码弱配置"),
    ("PostgreSQL", "默认", "postgres", "postgres", "pg", ""),
    ("MongoDB", "默认", "admin", "", "mongo", "未授权"),
    ("Neo4j", "默认", "neo4j", "neo4j", "bolt", "初始需改"),
    ("CouchDB", "默认", "admin", "admin", "http", ""),
    ("InfluxDB", "默认", "admin", "admin", "http", ""),
    # --- 中间件/Web ---
    ("Apache", "Tomcat Manager", "tomcat", "tomcat", "web", "默认用户"),
    ("Apache", "Tomcat Manager", "admin", "admin", "web", ""),
    ("Apache", "Tomcat Manager", "role1", "tomcat", "web", "默认用户"),
    ("Apache", "Tomcat Manager", "both", "tomcat", "web", "默认用户"),
    ("Oracle", "WebLogic", "weblogic", "weblogic", "web", "常见默认"),
    ("Oracle", "WebLogic", "system", "weblogic", "web", ""),
    ("Oracle", "WebLogic", "weblogic", "welcome1", "web", "默认策略"),
    ("Oracle", "WebLogic", "weblogic", "weblogic1", "web", ""),
    ("RedHat", "JBoss", "admin", "admin", "jmx/web", ""),
    ("WildFly", "管理端", "admin", "admin", "web", ""),
    ("IIS", "FTP", "Administrator", "admin", "ftp", "常见弱配置"),
    ("Nginx", "UI类管理", "admin", "admin", "web", ""),
    # --- 应用/运维工具 ---
    ("Jenkins", "初始", "admin", "", "web", "initialAdminPassword"),
    ("GitLab", "初始", "root", "5iveL!fe", "web", "旧版初始"),
    ("Zabbix", "前端", "Admin", "zabbix", "web", "A大写"),
    ("Grafana", "默认", "admin", "admin", "web", ""),
    ("Kibana", "默认", "elastic", "changeme", "http", "旧版"),
    ("Prometheus", "Alertmanager", "admin", "admin", "web", ""),
    ("Nacos", "默认", "nacos", "nacos", "web", ""),
    ("Nacos", "默认", "nacos", "nacos!@#456", "web", "常见强改"),
    ("Druid", "监控", "admin", "admin", "web", "常见配置"),
    ("Druid", "监控", "admin", "123456", "web", "常见配置"),
    ("Skywalking", "UI", "admin", "admin", "web", ""),
    ("MinIO", "旧默认", "minioadmin", "minioadmin", "s3", ""),
    ("JFrog", "Artifactory", "admin", "password", "web", ""),
    ("SonarQube", "默认", "admin", "admin", "web", ""),
    ("Rundeck", "默认", "admin", "admin", "web", ""),
    ("Gerrit", "默认", "admin", "admin", "web", ""),
    ("Nexus", "默认", "admin", "admin123", "web", ""),
    ("RabbitMQ", "默认", "guest", "guest", "amqp/mgmt", ""),
    ("ActiveMQ", "默认", "admin", "admin", "web", ""),
    ("Kafka", "Manager/CMAK", "admin", "admin", "web", ""),
    ("Spark", "UI", "admin", "admin", "web", ""),
    ("Hadoop", "HDFS Web", "hdfs", "hdfs", "web", ""),
    ("Cloudera", "Manager", "admin", "admin", "web", ""),
    ("Ambari", "默认", "admin", "admin", "web", ""),
    ("Pentaho", "默认", "admin", "password", "web", ""),
    ("JasperReports", "默认", "jasperadmin", "jasperadmin", "web", ""),
    ("Moodle", "默认", "admin", "admin", "web", ""),
    ("WordPress", "常见弱配置", "admin", "admin", "web", ""),
    ("phpMyAdmin", "弱配置", "root", "root", "web", ""),
    ("phpMyAdmin", "弱配置", "root", "mysql", "web", ""),
    ("Adminer", "弱配置", "root", "", "web", ""),
    ("WordPress", "phpmyadmin", "phpmyadmin", "phpmyadmin", "web", ""),
    ("Metabase", "示例", "admin", "admin", "web", ""),
    ("Superset", "示例", "admin", "admin", "web", ""),
    ("Jira", "默认", "admin", "admin", "web", ""),
    ("Confluence", "默认", "admin", "admin", "web", ""),
    ("Bitbucket", "默认", "admin", "admin", "web", ""),
    ("Trello", "企业版常见", "admin", "admin", "web", ""),
    ("禅道", "默认", "admin", "123456", "web", ""),
    ("禅道", "默认", "admin", "admin", "web", ""),
    ("用友", "NC/ERP", "admin", "admin", "web", ""),
    ("金蝶", "K3", "administrator", "admin", "web", ""),
    ("通达OA", "默认", "admin", "admin", "web", "空口令常见"),
    ("泛微", "e-cology", "sysadmin", "1", "web", "常见默认"),
    ("致远", "OA", "system", "system", "web", ""),
    ("蓝凌", "OA", "admin", "admin", "web", ""),
    ("万户OA", "默认", "admin", "123456", "web", ""),
    ("睿博士", "默认", "admin", "admin", "web", ""),
    ("大华", "DSS", "system", "admin123", "web", ""),
    ("宇视", "NVR", "default", "123456", "web", ""),
    ("迈普", "交换机", "admin", "admin", "ssh", ""),
    ("烽火", "光猫", "telecomadmin", "telecomadmin", "web", ""),
    ("华为", "光猫", "telecomadmin", "admintelecom", "web", ""),
    ("中兴", "光猫", "telecomadmin", "nE7jA%5m", "web", ""),
    ("贝尔", "光猫", "telecomadmin", "nE7jA%5m", "web", ""),
    ("天邑", "光猫", "telecomadmin", "nE7jA%5m", "web", ""),
    # --- 云/容器 ---
    ("Kubernetes", "Dashboard", "admin", "admin", "k8s", "常见弱配置"),
    ("Docker", "Registry", "admin", "admin", "http", ""),
    ("Portainer", "默认", "admin", "admin", "web", "旧版"),
    ("Rancher", "默认", "admin", "admin", "web", "旧版"),
    ("OpenStack", "Horizon", "admin", "admin", "web", "弱部署"),
    ("Ceph", "Dashboard", "admin", "admin", "web", ""),
    ("GitLab", "Omnibus root", "root", "gitlab", "web", "常见弱改"),
    # --- 其他系统 ---
    ("Linux", "常见弱配置", "root", "123456", "ssh", ""),
    ("Linux", "常见弱配置", "root", "password", "ssh", ""),
    ("Windows", "常见弱配置", "administrator", "123456", "smb/rdp", ""),
    ("Windows", "常见弱配置", "administrator", "password", "smb/rdp", ""),
    ("Windows", "常见弱配置", "administrator", "admin", "smb/rdp", ""),
    ("Windows", "弱配置", "Administrator", "admin123", "smb/rdp", ""),
    ("Windows", "弱配置", "Administrator", "P@ssw0rd", "smb/rdp", ""),
    ("ESXi", "弱配置", "root", "123456", "ssh", ""),
    ("群晖", "DSM", "admin", "admin", "web", "旧版"),
    ("威联通", "QTS", "admin", "admin", "web", "旧版"),
    ("铁威马", "TOS", "admin", "admin", "web", ""),
    ("BUFFALO", "NAS", "admin", "password", "web", ""),
    ("Synology", "RT", "admin", "admin", "web", ""),
    ("NetApp", "ONTAP", "admin", "", "ssh", ""),
    ("Emerson", "Raritan", "admin", "raritan", "web", ""),
    ("APC", "UPS", "apc", "apc", "web/snmp", ""),
    ("Schneider", "UPS", "admin", "admin", "web", ""),
    ("Eaton", "UPS", "admin", "admin", "web", ""),
    ("Vertiv", "UPS", "admin", "admin", "web", ""),
    ("Dahua", "门禁", "admin", "111111", "web", ""),
    ("Honeywell", "楼宇", "admin", "admin", "web", ""),
    ("Siemens", "S7 PLC", "admin", "admin", "web", ""),
    ("Schneider", "Modicon", "admin", "admin", "web", ""),
    ("Rockwell", "PLC", "admin", "admin", "web", ""),
    ("Moxa", "NPort", "admin", "moxa", "web", ""),
    ("Moxa", "UC", "admin", "admin", "web", ""),
    ("Advantech", "工控机", "admin", "admin", "web", ""),
    ("研华", "WebAccess", "admin", "admin", "web", ""),
    ("Niagara", "Fox", "admin", "admin", "fox", ""),
    ("Tridium", "Niagara", "niagara", "niagara", "fox", ""),
]

# 厂商名 → 该厂商常见默认密码（用于组合扩展，均为公开已知的常用默认模式）
VENDOR_DEFAULT_PW = {
    "admin": ["admin", "1234", "12345", "123456", "password", "", "admin123", "12345678"],
    "root": ["root", "admin", "", "toor", "123456", "password", "admin123"],
    "cisco": ["cisco", "cisco123", "sanfran", "cisco!23"],
    "huawei": ["huawei", "huawei123", "admin@huawei.com", "Huawei12#$", "Admin@123"],
    "h3c": ["h3c", "h3capadmin", "admin", "huawei123"],
    "zte": ["zte", "zte123", "zhongxing", "root"],
    "tplink": ["admin", "admin123", "1234", "tplink"],
    "dlink": ["admin", "", "private", "dlink"],
    "netgear": ["password", "admin", "1234"],
    "asus": ["admin", "asus", "1234"],
    "fortinet": ["", "fortinet", "fortigate123"],
    "sangfor": ["admin", "sangfor", "admin123"],
    "hikvision": ["12345", "admin12345", "123456", "admin"],
    "dahua": ["admin", "admin123", "123456", "888888"],
    "uniview": ["123456", "admin", "admin123"],
    "vmware": ["vmware", "", "admin"],
    "mikrotik": ["", "admin", "admin123"],
    "ubnt": ["ubnt", "ubnt123", "admin"],
    "weblogic": ["weblogic", "welcome1", "weblogic1", "password"],
    "tomcat": ["tomcat", "admin", "password", "s3cret"],
    "tomcatmanager": ["tomcat", "tomcat", "role1", "admin"],
    "grafana": ["admin", "admin123", "grafana"],
    "zabbix": ["zabbix", "zabbix123", "admin"],
    "nacos": ["nacos", "nacos123", "nacos!@#456"],
    "jenkins": ["", "admin", "jenkins"],
    "gitlab": ["5iveL!fe", "gitlab", "admin"],
    "oracle": ["oracle", "changeme", "manager", "change_on_install"],
    "mysql": ["", "mysql", "root", "123456", "password"],
    "postgres": ["postgres", "postgres123", "admin", "password"],
    "mongodb": ["", "admin", "mongodb", "123456"],
    "redis": ["", "redis", "foobared", "123456"],
    "sonicwall": ["password", "admin", "sonicwall"],
    "juniper": ["netscreen", "juniper123", "admin"],
    "paloalto": ["admin", "paloalto", "admin123"],
    "sophos": ["admin", "sophos", "password"],
    "watchguard": ["readwrite", "admin", "watchguard"],
    "arris": ["password", "admin", "motorola"],
    "rapberry": ["raspberry"],
    "printer": ["1111", "1234", "admin", ""],
    "idrac": ["calvin", "root", "password"],
    "ilo": ["", "admin", "password"],
    "supermicro": ["ADMIN", "admin", "superuser"],
    "ibm": ["PASSW0RD", "passw0rd", "admin"],
    "apc": ["apc", "admin", "APC"],
    "moxa": ["moxa", "admin", "moxa123"],
    "siemens": ["admin", "siemens", "1234"],
    "synology": ["admin", "password", "1234"],
    "qnap": ["admin", "qnap", "1234"],
    "ruijie": ["admin", "ruijie", "admin123", "1234"],
    "hillstone": ["hillstone", "admin", "hillstone123"],
    "topsec": ["talent", "superman", "topsec"],
    "venus": ["venus@123", "admin", "venustech"],
    "nsfocus": ["sysmanager", "nsfocus", "admin"],
    "ldp": ["leadsec", "admin", "123456"],
}

VENDOR_USERNAMES = {
    "admin": ["admin"],
    "root": ["root"],
    "cisco": ["cisco", "admin"],
    "huawei": ["admin", "root"],
    "h3c": ["admin", "h3c"],
    "zte": ["admin", "zte", "root"],
    "tplink": ["admin"],
    "dlink": ["admin"],
    "netgear": ["admin"],
    "asus": ["admin"],
    "fortinet": ["admin"],
    "sangfor": ["admin", "sangfor"],
    "hikvision": ["admin"],
    "dahua": ["admin", "888888", "666666"],
    "uniview": ["admin", "default"],
    "vmware": ["root", "admin"],
    "mikrotik": ["admin"],
    "ubnt": ["ubnt", "admin"],
    "weblogic": ["weblogic", "system"],
    "tomcat": ["tomcat", "admin", "role1", "both"],
    "tomcatmanager": ["tomcat", "admin", "role1", "both", "manager"],
    "grafana": ["admin"],
    "zabbix": ["Admin", "admin", "zabbix"],
    "nacos": ["nacos"],
    "jenkins": ["admin"],
    "gitlab": ["root", "admin"],
    "oracle": ["sys", "system", "scott", "dbsnmp"],
    "mysql": ["root", "admin", "mysql"],
    "postgres": ["postgres", "admin", "pg"],
    "mongodb": ["admin", "root", "mongo"],
    "redis": ["", "redis"],
    "sonicwall": ["admin"],
    "juniper": ["admin", "netscreen", "root"],
    "paloalto": ["admin"],
    "sophos": ["admin"],
    "watchguard": ["admin", "status"],
    "arris": ["admin"],
    "rapberry": ["pi"],
    "printer": ["admin", "epson", "brother", "kyocera"],
    "idrac": ["root"],
    "ilo": ["Administrator", "admin"],
    "supermicro": ["ADMIN", "admin", "superuser"],
    "ibm": ["USERID", "admin"],
    "apc": ["apc", "device"],
    "moxa": ["admin"],
    "siemens": ["admin", "siemens"],
    "synology": ["admin"],
    "qnap": ["admin"],
    "ruijie": ["admin", "ruijie"],
    "hillstone": ["hillstone", "admin"],
    "topsec": ["superman", "admin"],
    "venus": ["admin", "sysadmin"],
    "nsfocus": ["sysmanager", "admin"],
    "ldp": ["admin", "leadsec"],
}


def build():
    credentials = []
    seen = set()

    def add(vendor, device, user, pw, proto, note, kind="default"):
        key = (user, pw)
        if key in seen or (user == "" and pw == ""):
            return
        seen.add(key)
        credentials.append({
            "vendor": vendor, "device": device, "username": user, "password": pw,
            "protocol": proto, "note": note, "kind": kind,
        })

    # 1) 精选真实默认
    for v, d, u, p, proto, note in CURATED:
        add(v, d, u, p, proto, note, kind="curated")

    # 2) 厂商组合扩展（vendor 键 → 用户名 × 默认密码 笛卡尔积）
    for vkey, pws in VENDOR_DEFAULT_PW.items():
        vname = vkey.upper() if vkey not in ("tplink", "h3c", "zte") else vkey.upper()
        users = VENDOR_USERNAMES.get(vkey, ["admin"])
        for u in users:
            for p in pws:
                add(vname, f"{vname} 常用默认组合", u, p, "auto", "厂商常用默认模式组合", kind="vendor_combo")

    # 3) 通用管理组合（各协议通用的常见初始口令）
    common_users = ["admin", "root", "administrator", "superadmin", "manager",
                    "test", "guest", "user", "operator", "support", "sys", "system"]
    common_pws = ["", "admin", "root", "1234", "12345", "123456", "12345678",
                  "password", "passw0rd", "P@ssw0rd", "changeme", "default",
                  "admin123", "root123", "toor", "test", "guest", "letmein",
                  "1qaz2wsx", "qwerty", "abc123", "000000", "888888", "666666",
                  "admin@123", "Admin@123", "admin#123", "P@ss1234", "Abc@1234"]
    for u in common_users:
        for p in common_pws:
            add("通用", "通用管理组合", u, p, "auto", "跨设备通用初始口令", kind="generic_combo")

    # 4) 年份后缀组合：常见管理员用户 × admin/root + 年份/季度后缀
    year_suffixes = [str(y) for y in range(1990, 2027)] + \
        [f"{y}{s}" for y in range(2015, 2027) for s in ("!", "@", "#")]
    for u in ("admin", "root", "administrator"):
        for base in ("admin", "root", "password", "123456", "qwerty"):
            for suf in year_suffixes:
                add("通用", "年份后缀组合", u, base + suf, "auto", "常见年份口令", kind="generic_combo")

    # 5) 运维常见账号组合（数据库/中间件专用账号）
    svc_users = ["sa", "oracle", "mysql", "postgres", "mongo", "redis", "tomcat",
                 "weblogic", "jboss", "jenkins", "git", "deploy", "backup",
                 "ftpuser", "pi", "ubnt", "cisco", "huawei", "hik", "dahua",
                 "log", "monitor", "zabbix", "nagios", "cacti", "haproxy"]
    svc_pws = ["", "123456", "password", "admin", "123456789", "123", "1234",
               "12345", "12345678", "1234567890", "abc123", "qwerty", "000000",
               "test", "test123", "1qaz2wsx", "qwerty123", "iloveyou", "monkey",
               "111111", "888888", "666666", "letmein", "welcome", "welcome1",
               "changeme", "default", "passw0rd", "P@ssw0rd", "P@ssw0rd123"]
    for u in svc_users:
        for p in svc_pws:
            add("通用", "服务账号组合", u, p, "auto", "服务账号常见口令", kind="generic_combo")

    return credentials


def main():
    credentials = build()
    data = {
        "meta": {
            "name": "default_credentials",
            "version": "5.0.0",
            "total": len(credentials),
            "description": "设备/系统默认凭据库：真实出厂默认 + 厂商常用默认组合 + 通用管理组合",
        },
        "credentials": credentials,
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=None), encoding="utf-8")
    print(f"default_credentials.json: {len(credentials)} entries")
    if len(credentials) < 1000:
        sys.exit(1)


if __name__ == "__main__":
    main()
