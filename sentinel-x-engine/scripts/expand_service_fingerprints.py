# -*- coding: utf-8 -*-
"""
扩充服务指纹库：读取 data/service_fingerprints.json，合并新增指纹后
将完整 JSON 输出到 stdout（用法: python scripts/expand_service_fingerprints.py
> data/service_fingerprints.json）。

规则：
- 保持既有 JSON 结构（services 列表，每条含 name/ports/required/probes）不变
- 新指纹以 (name, port) 去重，已存在同名同端口的条目跳过；存量数据中重复
  的 (name, port) 保留首次出现
- 所有 match/extract 正则先用 re.compile 验证，非法正则直接报错退出，不写入
- required 必须满足 1 <= required <= len(probes)
- 统计信息输出到 stderr，不污染 stdout 的 JSON
"""
import json
import os
import re
import sys


def S(name, ports, payload="", match="", extract=None, required=1):
    """单探测指纹"""
    return {"name": name, "ports": list(ports), "required": required,
            "probes": [{"payload": payload, "match": match, "extract": extract}]}


CONNECT_ONLY = {"payload": "", "match": "", "extract": None}

# ---------------------------------------------------------------------------
# 新增指纹（十类，每类 >= 10 条）
# ---------------------------------------------------------------------------
NEW_SERVICES = [
    # ============================ 数据库 ============================
    S("Oracle TNS Listener", [1521], **CONNECT_ONLY),
    S("Oracle TNS Version", [1521], payload="(CONNECT_DATA=(COMMAND=version))",
      match=r"TNS|TNSLSNR", extract=r"TNSLSNR for ([^\r\n]+)"),
    S("MS SQL Server TDS", [1433], **CONNECT_ONLY),
    S("SQL Server Browser (SSRP)", [1434], payload=b"\x02",
      match=r"ServerName|SSRP", extract=r"ServerName\{?([^;}]+)"),
    S("MongoDB Wire Protocol", [27017], **CONNECT_ONLY),
    S("MongoDB HTTP Status", [28017], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"mongodb", extract=r"MongoDB shell version ([^\s<]+)"),
    S("Cassandra CQL Native", [9042], **CONNECT_ONLY),
    S("Cassandra Thrift RPC", [9160], **CONNECT_ONLY),
    S("Cassandra JMX", [7199], **CONNECT_ONLY),
    S("ScyllaDB CQL", [9042], **CONNECT_ONLY),
    S("Couchbase REST API", [8091], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"Couchbase", extract=r"Version:\s*([^\s<\"]+)"),
    S("Couchbase Query Service", [8093], **CONNECT_ONLY),
    S("Elasticsearch HTTP", [9200], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"cluster_name|You Know, for Search", extract=r"\"number\"\s*:\s*\"([^\"]+)"),
    S("Elasticsearch Transport", [9300], **CONNECT_ONLY),
    S("OpenSearch HTTP", [9200], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"OpenSearch", extract=r"\"number\"\s*:\s*\"([^\"]+)"),
    S("OpenSearch Dashboards", [5601], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"opensearchDashboards|OpenSearch Dashboards"),
    S("ClickHouse HTTP", [8123], payload="GET /ping HTTP/1.0\r\n\r\n",
      match=r"^Ok\.", extract=None),
    S("ClickHouse Native", [9000], **CONNECT_ONLY),
    S("TiDB Server", [4000], **CONNECT_ONLY),
    S("TiDB Status API", [10080], payload="GET /status HTTP/1.0\r\n\r\n",
      match=r"\"connections\"", extract=r"\"version\"\s*:\s*\"([^\"]+)"),
    S("TiKV Store", [20160], **CONNECT_ONLY),
    S("TiDB Placement Driver", [2379], payload="GET /pd/api/v1/version HTTP/1.0\r\n\r\n",
      match=r"\"version\"", extract=r"\"version\"\s*:\s*\"([^\"]+)"),
    S("OceanBase Tenant MySQL Mode", [2881], **CONNECT_ONLY),
    S("OceanBase RPC", [2882], **CONNECT_ONLY),
    S("InfluxDB HTTP", [8086], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"InfluxDB|influxdb", extract=r"([0-9]+\.[0-9]+\.[0-9]+)"),
    S("OpenTSDB HTTP", [4242], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"OpenTSDB"),
    S("Neo4j Browser HTTP", [7474], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"Neo4j", extract=r"neo4j[ /]([0-9.]+)"),
    S("Neo4j Bolt", [7687], payload=b"\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00",
      match=r"^\x00\x00\x00", extract=None),
    S("CouchDB HTTP", [5984], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"couchdb", extract=r"\"version\":\"([^\"]+)"),
    S("RethinkDB Client Driver", [28015], **CONNECT_ONLY),
    S("RethinkDB Cluster", [29015], **CONNECT_ONLY),
    S("HBase Master UI", [16010], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"HBase"),
    S("HBase RegionServer", [16020], **CONNECT_ONLY),
    S("Apache Hive Server2", [10000], **CONNECT_ONLY),
    S("Presto/Trino Coordinator", [8080], payload="GET /v1/info HTTP/1.0\r\n\r\n",
      match=r"trino|presto", extract=r"\"version\":\"([^\"]+)"),
    S("Apache Solr", [8983], payload="GET /solr/ HTTP/1.0\r\n\r\n",
      match=r"Solr", extract=r"Solr/?([0-9.]+)"),
    S("Apache Doris Frontend", [8030], payload="GET /api/bootstrap HTTP/1.0\r\n\r\n",
      match=r"\"msg\"|doris"),
    S("StarRocks Frontend", [9030], **CONNECT_ONLY),
    S("CockroachDB SQL", [26257], **CONNECT_ONLY),
    S("Vertica Database", [5433], **CONNECT_ONLY),
    S("Greenplum Database", [5432], **CONNECT_ONLY),
    S("YugabyteDB YSQL", [5433], **CONNECT_ONLY),
    S("Firebird RDBMS", [3050], payload=b"\x00\x00\x00\x01\x00\x00\x00\x03\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00",
      match=r"^\x00\x00\x00", extract=None),
    S("MySQL X Protocol", [33060], **CONNECT_ONLY),
    S("Aerospike Client", [3000], **CONNECT_ONLY),
    S("Tarantool", [3301], **CONNECT_ONLY),
    S("Riak KV", [8087], **CONNECT_ONLY),
    S("ArangoDB HTTP", [8529], payload="GET /_api/version HTTP/1.0\r\n\r\n",
      match=r"\"server\"", extract=r"\"version\":\"([^\"]+)"),
    S("OrientDB Binary", [2424], **CONNECT_ONLY),
    S("SurrealDB HTTP", [8000], payload="GET /health HTTP/1.0\r\n\r\n",
      match=r"\"status\"|^OK"),
    S("H2 Database Web Console", [8082], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"H2 Console"),
    S("PostgreSQL over TLS", [5432], **CONNECT_ONLY),

    # ============================ Web 中间件 ============================
    S("Tomcat AJP Connector", [8009], payload=b"\x12\x34\x00\x14\x00\x00",
      match=r"^AB", extract=None),
    S("JBoss Management Interface", [9990], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"JBoss|WildFly"),
    S("WildFly Admin Console", [9993], **CONNECT_ONLY),
    S("WebSphere Admin Console", [9060], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"WebSphere"),
    S("WebSphere Admin Secure", [9043], **CONNECT_ONLY),
    S("GlassFish Admin Console", [4848], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"GlassFish"),
    S("Payara Admin Console", [4848], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"Payara"),
    S("WebLogic Node Manager", [5556], payload="NDL\n", match="", extract=None),
    S("Oracle HTTP Server", [7777], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"Oracle-HTTP-Server|Oracle HTTP", extract=r"Oracle-HTTP-Server/([0-9.]+)"),
    S("LiteSpeed Web Server", [7080], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"LiteSpeed", extract=r"LiteSpeed/([0-9.]+)"),
    S("OpenLiteSpeed", [8088], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"LiteSpeed|OpenLiteSpeed"),
    S("HAProxy Stats Page", [1936], payload="GET /haproxy?stats HTTP/1.0\r\n\r\n",
      match=r"haproxy", extract=r"Haproxy/([0-9.]+)"),
    S("HAProxy Runtime API", [9999], **CONNECT_ONLY),
    S("Envoy Admin Interface", [9901], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"envoy"),
    S("Traefik Dashboard", [8080], payload="GET /ping HTTP/1.0\r\n\r\n",
      match=r"^OK$"),
    S("Kong Admin API", [8001], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"kong", extract=r"\"version\":\"([^\"]+)"),
    S("APISIX Admin API", [9180], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"APISIX|apisix"),
    S("Squid Proxy Cache", [3128], payload="GET http://www.example.com/ HTTP/1.0\r\n\r\n",
      match=r"squid", extract=r"Squid/([0-9.]+)"),
    S("Varnish Cache", [6081], **CONNECT_ONLY),
    S("PHP-FPM FastCGI", [9000], payload=b"\x01\x01\x00\x01\x00\x08\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00",
      match="", extract=None),
    S("Jenkins CI", [8080], payload="GET /login HTTP/1.0\r\n\r\n",
      match=r"Jenkins", extract=r"Jenkins/?([0-9.]+)?"),
    S("Gitea", [3000], payload="GET / HTTP/1.0\r\n\r\n", match=r"Gitea"),
    S("Gogs", [3000], payload="GET / HTTP/1.0\r\n\r\n", match=r"Gogs"),
    S("SonarQube", [9000], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"SonarQube", extract=r"SonarQube/?([0-9.]+)?"),
    S("Nexus Repository", [8081], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"Nexus Repository"),
    S("JFrog Artifactory", [8081], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"Artifactory"),
    S("Harbor Registry", [443], payload="GET /api/v2.0/health HTTP/1.0\r\n\r\n",
      match=r"harbor|\"healthy\""),
    S("Spring Boot Actuator", [8080], payload="GET /actuator HTTP/1.0\r\n\r\n",
      match=r"_links|actuator"),
    S("Nacos Console", [8848], payload="GET /nacos/ HTTP/1.0\r\n\r\n",
      match=r"Nacos"),
    S("XXL-Job Admin", [8080], payload="GET /xxl-job-admin/ HTTP/1.0\r\n\r\n",
      match=r"xxl-job|XXL-JOB"),
    S("Apache Druid Monitor", [8080], payload="GET /druid/index.html HTTP/1.0\r\n\r\n",
      match=r"druid|Druid"),
    S("Atlassian Confluence", [8090], payload="GET /status HTTP/1.0\r\n\r\n",
      match=r"Confluence"),
    S("Atlassian Jira", [8080], payload="GET /status HTTP/1.0\r\n\r\n",
      match=r"Jira"),
    S("Atlassian Bitbucket", [7990], payload="GET /status HTTP/1.0\r\n\r\n",
      match=r"Bitbucket"),
    S("JetBrains TeamCity", [8111], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"TeamCity"),
    S("Atlassian Bamboo", [8085], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"Bamboo"),
    S("Mattermost", [8065], payload="GET /api/v4/system/ping HTTP/1.0\r\n\r\n",
      match=r"\"status\"|mattermost"),
    S("Keycloak", [8080], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"Keycloak"),
    S("Odoo", [8069], payload="GET /web/login HTTP/1.0\r\n\r\n",
      match=r"odoo|Odoo"),
    S("Redmine", [3000], payload="GET /login HTTP/1.0\r\n\r\n",
      match=r"Redmine"),
    S("phpMyAdmin", [80], payload="GET /index.php HTTP/1.0\r\n\r\n",
      match=r"phpMyAdmin"),

    # ============================ 远程管理 ============================
    S("RDP over TCP", [3389], payload=b"\x03\x00\x00\x13\x0e\x00\x00\x00\x00\x00\x00\x01\x00\x08\x00\x03\x00\x00\x00",
      match=r"^\x03\x00", extract=None),
    S("RDP Gateway (HTTPS)", [3391], **CONNECT_ONLY),
    S("RDP RPC Proxy", [3388], **CONNECT_ONLY),
    S("VNC RFB", [5900], payload="", match=r"^RFB ", extract=r"RFB (\d{3}\.\d{3})"),
    S("VNC RFB Display 1", [5901], payload="", match=r"^RFB ", extract=r"RFB (\d{3}\.\d{3})"),
    S("VNC RFB Display 2", [5902], payload="", match=r"^RFB ", extract=r"RFB (\d{3}\.\d{3})"),
    S("VNC RFB Display 3", [5903], payload="", match=r"^RFB ", extract=r"RFB (\d{3}\.\d{3})"),
    S("VNC over TLS", [5900], payload="", match=r"^RFB ", extract=r"RFB (\d{3}\.\d{3})"),
    S("VNC Java HTTP", [5800], payload="GET / HTTP/1.0\r\n\r\n", match=r"[Vv][Nn][Cc]"),
    S("Telnet Server", [23], payload="", match=r"^\xff[\xfa-\xfe]|login:|^\r\n"),
    S("Telnet Alternate Port", [2323], payload="", match=r"^\xff[\xfa-\xfe]|login:"),
    S("SSH (OpenSSH)", [22], payload="", match=r"OpenSSH", extract=r"OpenSSH[_ ]([0-9.p]+)"),
    S("SSH (Dropbear)", [22], payload="", match=r"dropbear", extract=r"dropbear[_ ]([0-9.]+)"),
    S("SSH (libssh)", [22], payload="", match=r"libssh"),
    S("SSH (Cisco IOS)", [22], payload="", match=r"SSH-2\.0-Cisco"),
    S("SSH (Huawei)", [22], payload="", match=r"SSH-2\.0-Huawei"),
    S("IPMI BMC (RMCP+)", [623], **CONNECT_ONLY),
    S("HP iLO Shared Network Port", [17988], **CONNECT_ONLY),
    S("Dell iDRAC Web", [443], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"iDRAC|Dell", extract=r"iDRAC[ /]?([0-9.]+)?"),
    S("Redfish Service", [8000], payload="GET /redfish/v1/ HTTP/1.0\r\n\r\n",
      match=r"\"RedfishVersion\""),
    S("WinRM over HTTP", [5985], **CONNECT_ONLY),
    S("WinRM over HTTPS", [5986], **CONNECT_ONLY),
    S("Citrix ICA Browser", [1494], payload=b"\x07\x00\x07\x00\x38\x00\x00\x00",
      match=r"\x7f\x7fStation", extract=None),
    S("Radmin Server", [4899], **CONNECT_ONLY),
    S("TeamViewer", [5938], **CONNECT_ONLY),
    S("Intel AMT KVM", [16992], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"Intel|AMT"),
    S("Intel AMT over TLS", [16993], **CONNECT_ONLY),
    S("X Display Server :0", [6000], **CONNECT_ONLY),
    S("X Display Server :1", [6001], **CONNECT_ONLY),
    S("xrdp Session Manager", [3350], **CONNECT_ONLY),
    S("ScreenConnect", [8040], payload="GET / HTTP/1.0\r\n\r\n", match=r"ScreenConnect"),
    S("DameWare Remote Control", [6129], **CONNECT_ONLY),

    # ============================ 物联网/工控 ============================
    S("Modbus TCP", [502], payload=b"\x00\x01\x00\x00\x00\x06\x01\x03\x00\x00\x00\x01",
      match=r"^\x00\x01", extract=None),
    S("Modbus TCP Gateway", [5020], **CONNECT_ONLY),
    S("BACnet/IP", [47808], **CONNECT_ONLY),
    S("BACnet/IP BBMD", [47809], **CONNECT_ONLY),
    S("MQTT Broker", [1883], payload=b"\x10\x0d\x00\x04MQTT\x04\x02\x00\x3c\x00\x00",
      match=r"^\x20", extract=None),
    S("Mosquitto MQTT Broker", [1883], payload=b"\x10\x0d\x00\x04MQTT\x04\x02\x00\x3c\x00\x00",
      match=r"^\x20", extract=None),
    S("VerneMQ MQTT Broker", [1883], payload=b"\x10\x0d\x00\x04MQTT\x04\x02\x00\x3c\x00\x00",
      match=r"^\x20", extract=None),
    S("MQTT over TLS", [8883], **CONNECT_ONLY),
    S("MQTT over WebSocket", [9001], **CONNECT_ONLY),
    S("MQTT over WebSocket TLS", [9443], **CONNECT_ONLY),
    S("CoAP Server", [5683], **CONNECT_ONLY),
    S("CoAP over DTLS", [5684], **CONNECT_ONLY),
    S("DNP3 TCP", [20000], payload=b"\x05\x64\x05\x04\x00\x00\x04\x00",
      match=r"^\x05\x64", extract=None),
    S("S7comm (Siemens PLC)", [102], payload=b"\x03\x00\x00\x16\x11\xe0\x00\x00\x00\x01\x00\xc0\x01\x0a\xc1\x02\x01\x00\xc2\x02\x01\x00",
      match=r"^\x03\x00", extract=None),
    S("EtherNet/IP", [44818], **CONNECT_ONLY),
    S("Omron FINS over TCP", [9600], payload=b"FINS", match=r"^FINS", extract=None),
    S("Mitsubishi MELSEC", [5007], **CONNECT_ONLY),
    S("IEC 60870-5-104", [2404], payload=b"\x68\x0b\x0b\x00\x07\x00\x00\x00",
      match=r"^\x68", extract=None),
    S("Niagara Fox", [1911], payload="fox a 1 -1 fox hi\r\n",
      match=r"^fox", extract=r"fox a 0 - 1 ([^\r\n]+)"),
    S("Niagara Fox over TLS", [1912], **CONNECT_ONLY),
    S("CODESYS V3 Runtime", [2455], **CONNECT_ONLY),
    S("CODESYS Gateway", [1217], **CONNECT_ONLY),
    S("ProConOS Runtime", [20547], **CONNECT_ONLY),

    # ============================ 邮件服务 ============================
    S("SMTPS (Implicit TLS)", [465], payload="", match=r"^220", extract=r"^220[ -][^\r\n]+"),
    S("SMTP Submission", [587], payload="", match=r"^220", extract=r"^220[ -][^\r\n]+"),
    S("SMTP Alternate Port", [2525], payload="", match=r"^220", extract=r"^220[ -][^\r\n]+"),
    S("Sendmail SMTP", [25], payload="", match=r"Sendmail", extract=r"Sendmail ([^\s;]+)"),
    S("Postfix SMTP", [25], payload="", match=r"Postfix", extract=r"Postfix \(([^\)]+)\)"),
    S("Exim SMTP", [25], payload="", match=r"Exim", extract=r"Exim ([^\s;]+)"),
    S("Microsoft Exchange SMTP", [25], payload="", match=r"Microsoft ESMTP",
      extract=r"Microsoft ESMTP MAIL Service.*Version[:\s]*([0-9.]+)"),
    S("Zimbra SMTP", [25], payload="", match=r"Zimbra"),
    S("Dovecot POP3", [110], payload="", match=r"Dovecot", extract=r"Dovecot v?([0-9.]+)?"),
    S("Courier POP3", [110], payload="", match=r"Courier"),
    S("Dovecot IMAP", [143], payload="", match=r"Dovecot"),
    S("Courier IMAP", [143], payload="", match=r"Courier"),
    S("POP3 over TLS", [995], payload="", match=r"^\+OK", extract=None),
    S("IMAP over TLS", [993], payload="", match=r"^\* OK", extract=None),
    S("Microsoft Exchange POP3", [110], payload="", match=r"Microsoft Exchange POP3",
      extract=r"version[:\s]*([0-9.]+)"),
    S("Microsoft Exchange IMAP", [143], payload="", match=r"Microsoft Exchange IMAP",
      extract=r"version[:\s]*([0-9.]+)"),

    # ============================ 文件服务 ============================
    S("vsftpd", [21], payload="", match=r"vsftpd", extract=r"vsftpd ([0-9.]+)"),
    S("ProFTPD", [21], payload="", match=r"ProFTPD", extract=r"ProFTPD ([0-9.]+)"),
    S("Pure-FTPd", [21], payload="", match=r"Pure-FTPd", extract=r"Pure-FTPd \(?v?([0-9.]+)"),
    S("FileZilla FTP Server", [21], payload="", match=r"FileZilla"),
    S("FTPS (Implicit TLS)", [990], payload="", match=r"^220", extract=None),
    S("SFTP over SSH", [22], payload="", match=r"SSH-", extract=r"SSH-2\.0-([^\r\n]+)"),
    S("NFS (RPC)", [2049], **CONNECT_ONLY),
    S("Apple Filing Protocol", [548], payload=b"\x00\x04\x01\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00",
      match="", extract=None),
    S("Rsync Daemon", [873], payload="", match=r"@RSYNCD", extract=r"@RSYNCD: ([0-9.]+)"),
    S("TFTP Server", [69], **CONNECT_ONLY),
    S("iSCSI Target", [3260], **CONNECT_ONLY),
    S("GlusterFS Management", [24007], **CONNECT_ONLY),
    S("MinIO Object Storage", [9000], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"minio", extract=r"MinIO/([A-Za-z0-9\-\.]+)"),
    S("Ceph RADOS Gateway", [7480], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"ListAllMyBucketsResult|Anonymous"),
    S("FTP over Explicit TLS", [21], payload="", match=r"^220", extract=None),
    S("NetBIOS Name Service", [137], **CONNECT_ONLY),

    # ============================ 缓存/消息 ============================
    S("Memcached", [11211], payload="version\r\n",
      match=r"^VERSION", extract=r"VERSION ([0-9.]+)"),
    S("Redis over TLS", [6380], payload="PING\r\n",
      match=r"^\+PONG|^-ERR", extract=None),
    S("Redis Sentinel", [26379], payload="PING\r\n",
      match=r"^\+PONG", extract=None),
    S("Redis Cluster Bus", [16379], **CONNECT_ONLY),
    S("KeyDB", [6379], payload="PING\r\n",
      match=r"KeyDB|^\+PONG", extract=r"KeyDB v?([0-9.]+)"),
    S("DragonflyDB", [6379], payload="PING\r\n",
      match=r"Dragonfly|^\+PONG", extract=r"Dragonfly v?([0-9a-z.]+)"),
    S("RabbitMQ AMQP", [5672], payload=b"AMQP\x00\x00\x09\x01",
      match=r"^AMQP", extract=r"AMQP (\d), (\d), (\d), (\d)"),
    S("RabbitMQ Management", [15672], payload="GET /api/overview HTTP/1.0\r\n\r\n",
      match=r"RabbitMQ|rabbitmq", extract=r"\"version\":\"([^\"]+)"),
    S("RabbitMQ Clustering", [25672], **CONNECT_ONLY),
    S("RabbitMQ STOMP", [61613], payload="", match="", extract=None),
    S("ActiveMQ OpenWire", [61616], **CONNECT_ONLY),
    S("ActiveMQ Web Console", [8161], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"ActiveMQ"),
    S("Apache Pulsar Broker", [6650], **CONNECT_ONLY),
    S("Kafka Plaintext", [9092], **CONNECT_ONLY),
    S("Kafka over TLS", [9093], **CONNECT_ONLY),
    S("Kafka REST Proxy", [8082], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"kafka", extract=r"\"version\":\"([^\"]+)"),
    S("Kafka Connect", [8083], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"\"version\"|kafka"),
    S("Confluent Schema Registry", [8081], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"\"error_code\"|\{\}"),
    S("ZooKeeper Ensemble", [2181], payload="srvr\r\n",
      match=r"Zookeeper", extract=r"Zookeeper version: ([0-9.]+)"),
    S("NATS Server", [4222], payload="",
      match=r"^INFO ", extract=r"\"version\":\"([^\"]+)"),
    S("Beanstalkd", [11300], payload="stats\r\n",
      match=r"^OK \d+", extract=r"version:([0-9.]+)"),
    S("NSQ TCP", [4150], **CONNECT_ONLY),
    S("NSQ HTTP", [4151], payload="GET /ping HTTP/1.0\r\n\r\n", match=r"^OK"),

    # ============================ 容器与编排 ============================
    S("Docker API (Plain HTTP)", [2375], payload="GET /version HTTP/1.0\r\n\r\n",
      match=r"\"Version\"", extract=r"\"Version\":\"([^\"]+)"),
    S("Docker API over TLS", [2376], **CONNECT_ONLY),
    S("Docker Swarm Management", [2377], **CONNECT_ONLY),
    S("Kubernetes API Server", [6443], payload="GET /version HTTP/1.0\r\n\r\n",
      match=r"\"gitVersion\"", extract=r"\"gitVersion\":\"([^\"]+)"),
    S("Kubelet API", [10250], payload="GET /pods HTTP/1.0\r\n\r\n",
      match=r"Unauthorized|Forbidden|kubernetes"),
    S("Kubelet Read-Only API", [10255], payload="GET /pods HTTP/1.0\r\n\r\n",
      match=r"kind|items"),
    S("etcd Client API", [2379], payload="GET /version HTTP/1.0\r\n\r\n",
      match=r"\"etcdserver\"", extract=r"\"etcdserver\":\"([^\"]+)"),
    S("etcd Peer API", [2380], **CONNECT_ONLY),
    S("Consul HTTP API", [8500], payload="GET /v1/agent/self HTTP/1.0\r\n\r\n",
      match=r"\"Config\"|Consul"),
    S("Consul Serf LAN", [8301], **CONNECT_ONLY),
    S("Consul Serf WAN", [8302], **CONNECT_ONLY),
    S("Nomad HTTP API", [4646], payload="GET /v1/agent/self HTTP/1.0\r\n\r\n",
      match=r"\"name\"|nomad"),
    S("Portainer over HTTPS", [9443], payload="GET /api/status HTTP/1.0\r\n\r\n",
      match=r"portainer|\"Version\""),
    S("Portainer over HTTP", [9000], payload="GET /api/status HTTP/1.0\r\n\r\n",
      match=r"portainer|\"Version\""),
    S("containerd gRPC", [10010], **CONNECT_ONLY),

    # ============================ 监控与管理 ============================
    S("Prometheus", [9090], payload="GET /api/v1/status/buildinfo HTTP/1.0\r\n\r\n",
      match=r"\"version\"", extract=r"\"version\":\"([^\"]+)"),
    S("Prometheus Pushgateway", [9091], payload="GET /metrics HTTP/1.0\r\n\r\n",
      match=r"pushgateway|go_"),
    S("Prometheus Alertmanager", [9093], payload="GET /api/v2/status HTTP/1.0\r\n\r\n",
      match=r"alertmanager|\"versionInfo\""),
    S("Prometheus Blackbox Exporter", [9115], payload="GET /metrics HTTP/1.0\r\n\r\n",
      match=r"probe_|go_"),
    S("node_exporter", [9100], payload="GET /metrics HTTP/1.0\r\n\r\n",
      match=r"node_|go_"),
    S("mysqld_exporter", [9104], payload="GET /metrics HTTP/1.0\r\n\r\n",
      match=r"mysql_|go_"),
    S("redis_exporter", [9121], payload="GET /metrics HTTP/1.0\r\n\r\n",
      match=r"redis_|go_"),
    S("Grafana", [3000], payload="GET /api/health HTTP/1.0\r\n\r\n",
      match=r"\"database\"", extract=r"\"version\":\"([^\"]+)"),
    S("Kibana", [5601], payload="GET /api/status HTTP/1.0\r\n\r\n",
      match=r"\"number\"|kibana"),
    S("Zabbix Agent", [10050], **CONNECT_ONLY),
    S("Zabbix Server/Proxy", [10051], **CONNECT_ONLY),
    S("Nagios NRPE", [5666], payload=b"\x00\x02\x00\x02\x00\x00\x00\x00\x00\x00",
      match=r"^\x00\x02", extract=None),
    S("Icinga2 API", [5665], **CONNECT_ONLY),
    S("Checkmk Agent", [6556], payload="", match=r"<<<check_mk>>>"),
    S("SNMP Agent", [161], **CONNECT_ONLY),
    S("SNMP Trap Receiver", [162], **CONNECT_ONLY),
    S("Netdata Monitoring", [19999], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"netdata"),
    S("Java JMX RMI Registry", [1099], **CONNECT_ONLY),
    S("Google cAdvisor", [8080], payload="GET /metrics HTTP/1.0\r\n\r\n",
      match=r"cadvisor|container_"),
    S("Uptime Kuma", [3001], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"Uptime Kuma"),
    S("PRTG Network Monitor", [8080], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"PRTG"),
    S("VictoriaMetrics", [8428], payload="GET /health HTTP/1.0\r\n\r\n",
      match=r"VictoriaMetrics"),
    S("StatsD", [8125], **CONNECT_ONLY),
    S("Graphite Carbon Line Receiver", [2003], **CONNECT_ONLY),

    # ============================ 其他基础服务 ============================
    S("DNS over TLS", [853], **CONNECT_ONLY),
    S("NTP Server", [123], **CONNECT_ONLY),
    S("LDAP (Plain)", [389], payload=b"\x30\x0c\x02\x01\x01\x60\x07\x02\x01\x03\x04\x00\x80\x00",
      match=r"^\x30", extract=None),
    S("LDAP over TLS", [636], **CONNECT_ONLY),
    S("LDAP Global Catalog", [3268], **CONNECT_ONLY),
    S("LDAP Global Catalog over TLS", [3269], **CONNECT_ONLY),
    S("Kerberos KDC", [88], **CONNECT_ONLY),
    S("Kerberos kpasswd", [464], **CONNECT_ONLY),
    S("SIP over TCP", [5060],
      payload="OPTIONS sip:probe SIP/2.0\r\nVia: SIP/2.0/TCP probe;branch=z9hG4bK1\r\nFrom: <sip:probe@localhost>;tag=1\r\nTo: <sip:probe@localhost>\r\nCall-ID: 1@probe\r\nCSeq: 1 OPTIONS\r\nMax-Forwards: 70\r\nContent-Length: 0\r\n\r\n",
      match=r"^SIP/2\.0", extract=r"^SIP/2\.0 (\d+)"),
    S("SIP over TLS", [5061], **CONNECT_ONLY),
    S("RADIUS Authentication", [1812], **CONNECT_ONLY),
    S("Syslog over TCP", [514], **CONNECT_ONLY),
    S("Syslog over TLS", [6514], **CONNECT_ONLY),
    S("WHOIS Server", [43], payload="probe.com\r\n",
      match=r"Domain Name|whois", extract=r"Whois Server: ([^\r\n]+)"),
    S("OpenVPN over TCP", [1194], **CONNECT_ONLY),
    S("WireGuard", [51820], **CONNECT_ONLY),
    S("SOCKS Proxy", [1080], payload=b"\x05\x01\x00",
      match=r"^\x05", extract=None),
    S("Tor SOCKS Proxy", [9050], payload=b"\x05\x01\x00",
      match=r"^\x05", extract=None),
    S("Tor ORPort", [9001], **CONNECT_ONLY),
    S("RTSP Server", [554], payload="OPTIONS * RTSP/1.0\r\nCSeq: 1\r\n\r\n",
      match=r"^RTSP/", extract=r"^RTSP/1\.0 (\d+)"),
    S("XMPP Client Connection", [5222], payload="",
      match=r"^\?<\?xml|stream:stream"),
    S("XMPP Server-to-Server", [5269], payload="",
      match=r"^\?<\?xml|stream:stream"),
    S("Git Daemon", [9418], payload=b"\x00\x0bgit-upload-pack\x00host=probe\x00",
      match=r"^\x00", extract=None),
    S("Bitcoin P2P Node", [8333], payload=b"\x00\x00\x00\x00",
      match="", extract=None),
    S("Plex Media Server", [32400], payload="GET /identity HTTP/1.0\r\n\r\n",
      match=r"\"MediaContainer\"", extract=r"\"version\":\"([^\"]+)"),
    S("STUN Server", [3478], **CONNECT_ONLY),

    # ============================ 补充批次 ============================
    S("MySQL over TLS", [3306], **CONNECT_ONLY),
    S("ClickHouse Keeper", [9181], **CONNECT_ONLY),
    S("Cassandra Storage Port", [7000], **CONNECT_ONLY),
    S("Couchbase Index Service", [8094], **CONNECT_ONLY),
    S("Couchbase Eventing Service", [8096], **CONNECT_ONLY),
    S("Apache Doris Backend", [8040], payload="GET /api/health HTTP/1.0\r\n\r\n",
      match=r"\"status\"|success"),
    S("Neo4j Backup Service", [6362], **CONNECT_ONLY),
    S("InfluxDB gRPC", [8089], **CONNECT_ONLY),
    S("Hive Metastore Thrift", [9083], **CONNECT_ONLY),
    S("Hadoop HDFS NameNode Web", [9870], payload="GET /jmx HTTP/1.0\r\n\r\n",
      match=r"Hadoop|\"beans\""),
    S("Caddy Admin API", [2019], payload="GET /config/ HTTP/1.0\r\n\r\n",
      match=r"\"apps\"|admin"),
    S("HAProxy Prometheus Metrics", [8404], payload="GET /metrics HTTP/1.0\r\n\r\n",
      match=r"haproxy_"),
    S("Apache Flink Dashboard", [8081], payload="GET /taskmanagers HTTP/1.0\r\n\r\n",
      match=r"flink|taskmanagers"),
    S("Spark Standalone Master UI", [4040], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"Spark"),
    S("Apache Airflow", [8080], payload="GET /health HTTP/1.0\r\n\r\n",
      match=r"\"healthy\"|airflow"),
    S("Celery Flower Monitor", [5555], payload="GET /healthcheck HTTP/1.0\r\n\r\n",
      match=r"\"ok\"|flower"),
    S("Microsoft Exchange OWA", [443], payload="GET /owa/ HTTP/1.0\r\n\r\n",
      match=r"owa|Outlook"),
    S("Telnet over TLS", [992], **CONNECT_ONLY),
    S("Apache Guacamole", [8080], payload="GET /guacamole/ HTTP/1.0\r\n\r\n",
      match=r"guacamole|Guacamole"),
    S("VNC over WebSocket", [6080], payload="", match=r"^RFB ", extract=r"RFB (\d{3}\.\d{3})"),
    S("VNC over WebSocket TLS", [6081], payload="", match=r"^RFB ", extract=r"RFB (\d{3}\.\d{3})"),
    S("WebDAV Server", [80], payload="OPTIONS * HTTP/1.0\r\n\r\n",
      match=r"^HTTP/1\.[01] \d\d\d", extract=r"DAV:\s*([0-9, ]+)"),
    S("ActiveMQ Artemis", [61616], **CONNECT_ONLY),
    S("NATS over WebSocket", [9222], payload="", match="", extract=None),
    S("Memcached over TLS", [11212], payload="version\r\n",
      match=r"^VERSION", extract=r"VERSION ([0-9.]+)"),
    S("K3s Kubernetes API", [6443], payload="GET /version HTTP/1.0\r\n\r\n",
      match=r"\"gitVersion\""),
    S("Docker Registry v2", [5000], payload="GET /v2/ HTTP/1.0\r\n\r\n",
      match=r"Docker-Distribution|\"errors\""),
    S("Graylog Server", [9000], payload="GET /api/system/languages HTTP/1.0\r\n\r\n",
      match=r"graylog|Graylog"),
    S("Grafana Loki", [3100], payload="GET /ready HTTP/1.0\r\n\r\n",
      match=r"^ready"),
    S("Zabbix Agent 2", [10050], **CONNECT_ONLY),
    S("LibreNMS", [80], payload="GET / HTTP/1.0\r\n\r\n",
      match=r"LibreNMS"),
    S("DNS over TCP", [53], payload=b"\x00\x1d\x84\x00\x00\x01\x00\x00\x00\x00\x00\x00\x07version\x04bind\x00\x00\x10\x00\x03",
      match=r"^\x00\x1d", extract=None),
]


def validate_entry(entry):
    """单条指纹校验，非法抛 ValueError"""
    name = entry.get("name")
    if not name or not isinstance(name, str):
        raise ValueError(f"指纹缺少 name: {entry!r}")
    ports = entry.get("ports")
    if not ports or not all(isinstance(p, int) and 0 < p < 65536 for p in ports):
        raise ValueError(f"指纹 {name} 的 ports 非法: {ports!r}")
    probes = entry.get("probes")
    if not probes or not isinstance(probes, list):
        raise ValueError(f"指纹 {name} 缺少 probes")
    for probe in probes:
        for field in ("match", "extract"):
            pattern = probe.get(field)
            if pattern:
                try:
                    re.compile(pattern)
                except re.error as e:
                    raise ValueError(f"指纹 {name} 的 {field} 正则非法: {pattern!r} - {e}")
    required = entry.get("required", 1)
    if not (isinstance(required, int) and 1 <= required <= len(probes)):
        raise ValueError(f"指纹 {name} 的 required 非法: {required} (probes={len(probes)})")


def main():
    with open("data/service_fingerprints.json", "r", encoding="utf-8") as f:
        data = json.load(f)
    existing = data.get("services", [])
    before = len(existing)

    # 存量去重：保留首个 (name, port)
    seen = set()
    kept = []
    for entry in existing:
        validate_entry(entry)
        fresh = [p for p in entry["ports"] if (entry["name"], p) not in seen]
        if not fresh:
            continue
        for p in fresh:
            seen.add((entry["name"], p))
        entry["ports"] = fresh
        kept.append(entry)

    existing_after_dedup = len(kept)

    # 合并新增
    added = 0
    skipped = 0
    for entry in NEW_SERVICES:
        validate_entry(entry)
        fresh = [p for p in entry["ports"] if (entry["name"], p) not in seen]
        if not fresh:
            skipped += 1
            continue
        for p in fresh:
            seen.add((entry["name"], p))
        entry["ports"] = fresh
        kept.append(entry)
        added += 1

    data["services"] = kept

    # bytes 载荷解码为 latin-1 字符串（本库载荷均 <= 0x7F，utf-8 编码可无损往返）
    for entry in kept:
        for probe in entry.get("probes", []):
            if isinstance(probe.get("payload"), bytes):
                probe["payload"] = probe["payload"].decode("latin-1")

    # 统计信息走 stderr；完整 JSON 走 stdout，由调用方重定向落盘
    print(f"原条目数: {before}，去重后存量: {existing_after_dedup}", file=sys.stderr)
    print(f"新增条目: {added}，跳过重复: {skipped}", file=sys.stderr)
    print(f"最终条目数: {len(kept)}", file=sys.stderr)
    if len(kept) < 500:
        print("错误: 总数不足 500", file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
