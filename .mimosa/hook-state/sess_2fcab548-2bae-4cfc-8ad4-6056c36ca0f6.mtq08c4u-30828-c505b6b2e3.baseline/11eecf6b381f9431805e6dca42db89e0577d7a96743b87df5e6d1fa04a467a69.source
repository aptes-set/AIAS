# -*- coding: utf-8 -*-
"""
扩充服务指纹库：合并现有 data/service_fingerprints.json 与本脚本中的新增指纹。

用法（JSON 输出到 stdout，由调用方重定向到目标文件，脚本本身不写盘）：
    python scripts/build_service_fingerprints.py > data/service_fingerprints.json

规则：
- JSON 结构保持 {"services": [{name, ports, required, probes: [{payload, match, extract}]}]}
- 按 (name.lower(), port) 去重，已存在的 (name, port) 不重复写入
- 所有 match/extract 正则必须能通过 re.compile，否则拒绝写入
- required 必须满足 1 <= required <= len(probes)
"""
import json
import os
import re
import sys

GET = "GET / HTTP/1.0\r\n\r\n"
NULL = ""


def mk(name, ports, probes, required=1):
    return {"name": name, "ports": list(ports), "required": required,
            "probes": [{"payload": p, "match": m, "extract": e} for p, m, e in probes]}


DATABASES = [
    mk("Oracle TNS Listener", [1521, 1522, 1526], [(NULL, r"TNS-12535|TNS-12560|\(DESCRIPTION=\(CONNECT_DATA=", r"\(VERSION=([\d.]+)\)")]),
    mk("Oracle Database (TNS)", [1521], [(GET, r"TNS-12535", None)]),
    mk("Oracle XDB", [8080, 2100], [(GET, r"Oracle XML DB|Oracle-Application-Server", r"Oracle[- ]XML[- ]DB")]),
    mk("SQL Server TDS", [1433, 1434], [("\x12\x01\x00\x2f\x00\x00\x00\x00\x00\x00\x15\x00\x06\x01\x00\x1b\x00\x01\x02\x00\x1c\x00\x0c\x03\x00\x28\x00\x04\xff\x08\x00\x01\x55\x00\x00\x00\x4d\x53\x53\x51\x4c\x53\x65\x72\x76\x65\x72\x00", r"SQL Server", r"(\d+\.\d+\.\d+\.\d+)")]),
    mk("SQL Server Browser", [1434], [("\x02", r"ServerName|SSNETLIB", r"ServerName;([^;]+);")]),
    mk("SQL Server DAC", [1434, 1433], [(NULL, r"SQL Server", None)]),
    mk("PostgreSQL 9.x", [5432], [(NULL, r"PostgreSQL ([\d.]+)", r"PostgreSQL ([\d.]+)")]),
    mk("PostgreSQL 10+", [5432], [(NULL, r"PostgreSQL 1[0-9]", r"PostgreSQL (\d+)")]),
    mk("PgBouncer", [6432], [(NULL, r"PostgreSQL|pgbouncer", r"(\d+\.\d+\.?\d*)")]),
    mk("Citus Coordinator", [5432], [(NULL, r"citus", r"citus.*v?([\d.]+)")]),
    mk("CockroachDB", [26257, 8080], [(GET, r"cockroach|CockroachDB", r"cockroach.*v?([\d.]+)")]),
    mk("TiDB", [4000, 10080], [(GET, r"TiDB", r"TiDB.*v?([\d.]+)")]),
    mk("TiKV", [20160, 20180], [(NULL, r"TiKV", r"v?([\d.]+)")]),
    mk("PD (TiDB Placement Driver)", [2379, 2380], [(GET, r"Placement Driver|pd-server", r"v?([\d.]+)")]),
    mk("OceanBase", [2881, 2882], [(NULL, r"OceanBase", r"OceanBase[-_ ]?\w*\s*v?([\d.]+)")]),
    mk("MongoDB mongos", [27017, 27018], [(NULL, r"Mongos|mongos", r"([\d.]+)")]),
    mk("MongoDB Config Server", [27019], [(NULL, r"Mongod", r"([\d.]+)")]),
    mk("MongoDB TLS", [27017, 27018], [(NULL, r"MongoDB|mongodb", r"([\d.]+)")]),
    mk("Cassandra Native TLS", [9142], [(NULL, r" Cassandra|cql", r"([\d.]+)")]),
    mk("Cassandra Thrift", [9160], [(NULL, r"Cassandra|Thrift", r"([\d.]+)")]),
    mk("Cassandra JMX", [7199], [(NULL, r"jmx|rmi", None)]),
    mk("Couchbase REST", [8091, 18091], [(GET, r"couchbase|Couchbase Server", r"([\d.]+)")]),
    mk("Couchbase CAPI", [8092], [(GET, r"couchbase", None)]),
    mk("Couchbase Memcached Bucket", [11210, 11211], [(NULL, r"memcached|couchbase", None)]),
    mk("Elasticsearch Transport", [9300, 9301], [("\x00", r"ES\s|elasticsearch", r"([\d.]+)")]),
    mk("Elasticsearch TLS", [9200, 9243], [(GET, r"elasticsearch|cluster_name", r'"number"\s*:\s*"([\d.]+)"')]),
    mk("ClickHouse Native", [9000, 9004], [(NULL, r"ClickHouse", r"ClickHouse\s+([\d.]+)")]),
    mk("ClickHouse HTTP", [8123], [(GET, r"Ok\.", r"ClickHouse/([\d.]+)")]),
    mk("Apache HBase Master", [16000, 16010], [(GET, r"HBase", r"([\d.]+)")]),
    mk("Apache HBase RegionServer", [16020, 16030], [(NULL, r"HBase", None)]),
    mk("ArangoDB", [8529], [(GET, r"arango", r"version[\"':\s]+([\d.]+)")]),
    mk("OrientDB", [2424, 2480], [(GET, r"OrientDB", r"([\d.]+)")]),
    mk("RethinkDB", [28015, 8080], [(GET, r"rethinkdb", r"([\d.]+)")]),
    mk("Neo4j Bolt", [7687], [(NULL, r"Neo4j", r"Neo4j/([\d.]+)")]),
    mk("InfluxDB HTTP", [8086], [(GET, r"InfluxDB", r"InfluxDB\s+v?([\d.]+)")]),
    mk("MeiliSearch", [7700], [(GET, r"Meilisearch", r"Meilisearch\s+v?([\d.]+)")]),
    mk("Typesense", [8108], [(GET, r"typesense", r"([\d.]+)")]),
    mk("SurrealDB", [8000], [(GET, r"surrealdb|surreal", r"([\d.]+)")]),
    mk("Dgraph", [8080, 9080], [(GET, r"Dgraph", r"([\d.]+)")]),
    mk("Firebird (gds_db)", [3050], [(NULL, r"Firebird", r"Firebird\s*([\d.]+)")]),
    mk("MaxScale", [4006, 6603], [(NULL, r"MaxScale", r"([\d.]+)")]),
    mk("ProxySQL", [6032, 6033], [(NULL, r"ProxySQL|mysql", r"([\d.]+)")]),
    mk("Apache Hive Metastore", [9083], [(NULL, r"Thrift|hive", None)]),
    mk("Trino/Presto Coordinator", [8080, 8443], [(GET, r"Trino|Presto", r"(Trino|Presto)/([\d.]+)")]),
    mk("SphinxSearch", [9306, 9312], [(NULL, r"Sphinx", r"Sphinx\s+([\d.]+)")]),
    mk("VoltDB", [21212, 21211], [(NULL, r"VoltDB", None)]),
    mk("ScyllaDB", [9042, 9160], [(NULL, r"Scylla", r"([\d.]+)")]),
    mk("Manticore Search", [9306, 9308], [(NULL, r"Manticore", r"([\d.]+)")]),
]

WEB_MIDDLEWARE = [
    mk("Nginx 1.x", [80, 443, 8080], [(GET, r"Server: nginx/1\.", r"nginx/([\d.]+)")]),
    mk("Nginx Plus", [80, 443, 8080], [(GET, r"nginx/1\.\d+\.\d+\s*\(r", r"nginx/([\d.]+)")]),
    mk("Nginx Unit", [80, 8300], [(GET, r"Unit/", r"Unit/([\d.]+)")]),
    mk("Apache 2.4", [80, 443, 8080], [(GET, r"Apache/2\.4", r"Apache/([\d.]+)")]),
    mk("Apache 2.2", [80, 8080], [(GET, r"Apache/2\.2", r"Apache/([\d.]+)")]),
    mk("Apache Tomcat 8", [8080, 8443], [(GET, r"Apache-Coyote/1\.1", None)]),
    mk("Apache Tomcat 9+", [8080, 8443], [(GET, r"Apache-Coyote|Apache Tomcat", r"Tomcat/([\d.]+)")]),
    mk("Tomcat AJP", [8009, 8010], [("AB\x00\x01\x08\x00\x07\x00\x00\x12\x08\x00\x00\x00\x00", r"ajp|AJP", None)]),
    mk("IIS 7-8", [80, 443], [(GET, r"Microsoft-IIS/[78]", r"Microsoft-IIS/([\d.]+)")]),
    mk("IIS 10", [80, 443], [(GET, r"Microsoft-IIS/10", r"Microsoft-IIS/([\d.]+)")]),
    mk("WebLogic Administration Port", [7001, 7002], [(GET, r"WebLogic", r"WebLogic\s+Server\s+([\d.]+)")]),
    mk("WebSphere Admin Console", [9043, 9060, 8880], [(GET, r"WebSphere", r"([\d.]+)")]),
    mk("JBoss HTTP Invoker", [8080, 8083], [(GET, r"JBoss", r"JBoss\[?[\w\s]*\]?[\s:]*([\d.]+)")]),
    mk("Jetty 9", [8080, 8443, 9443], [(GET, r"Jetty\(9\.", r"Jetty")]),
    mk("Resin", [8080], [(GET, r"Resin", r"Resin/([\d.]+)")]),
    mk("Tengine", [80, 443, 8080], [(GET, r"Server: Tengine", r"Tengine/([\d.]+)")]),
    mk("OpenResty (Nginx)", [80, 443], [(GET, r"openresty", r"openresty/([\d.]+)")]),
    mk("Caddy 2", [80, 443, 2015, 2019], [(GET, r"Caddy", r"Caddy/([\d.]+)")]),
    mk("Caddy Admin API", [2019], [(GET, r"id\(\)\.", None)]),
    mk("GlassFish Admin", [4848], [(GET, r"GlassFish", r"GlassFish\s+Server\s+(?:Open\s+Source\s+Edition\s+)?([\d.]+)")]),
    mk("WildFly Management", [9990, 9993], [(GET, r"WildFly", r"([\d.]+)")]),
    mk("Undertow", [8080], [(GET, r"Undertow", r"Undertow/([\d.]+)")]),
    mk("Gunicorn 20+", [8000, 8080], [(GET, r"Server: gunicorn", r"gunicorn/([\d.]+)")]),
    mk("uWSGI (http router)", [8080, 9090], [(GET, r"uWSGI", r"uWSGI/([\d.]+)")]),
    mk("CherryPy", [8080], [(GET, r"CherryPy", r"CherryPy/([\d.]+)")]),
    mk("Werkzeug/Flask dev", [5000, 8080], [(GET, r"Werkzeug", r"Werkzeug/([\d.]+)")]),
    mk("Node.js Express", [3000, 8080], [(GET, r"X-Powered-By: Express", r"Express")]),
    mk("Kestrel (ASP.NET)", [5000, 5001], [(GET, r"Server: Kestrel", r"Kestrel")]),
    mk("Varnish Cache", [6081, 6082], [(GET, r"X-Varnish|Varnish", r"varnish\s+v?([\d.]+)")]),
    mk("HAProxy Stats", [9000, 1936], [(GET, r"HAProxy", r"HAProxy\s+version\s+([\d.]+)")]),
    mk("Envoy Proxy", [80, 9901], [(GET, r"envoy|x-envoy", r"envoy")]),
    mk("Traefik", [80, 8080], [(GET, r"Traefik", r"Traefik/v?([\d.]+)")]),
    mk("Kong Admin API", [8001, 8444], [(GET, r"kong", r"version\s*[\"':]\s*([\d.]+)")]),
    mk("APISIX", [9080, 9180], [(GET, r"APISIX|x-apisix", r"APISIX")]),
    mk("Lighttpd 1.4", [80, 8080], [(GET, r"lighttpd/1\.4", r"lighttpd/([\d.]+)")]),
    mk("Hiawatha", [80], [(GET, r"Hiawatha", r"Hiawatha v([\d.]+)")]),
    mk("Cherokee", [80, 9090], [(GET, r"Cherokee", r"Cherokee/([\d.]+)")]),
    mk("Apache mod_status", [80], [("GET /server-status HTTP/1.0\r\n\r\n", r"Apache Server Status", r"Apache/([\d.]+)")]),
    mk("LiteSpeed", [80, 7080], [(GET, r"LiteSpeed", r"LiteSpeed/([\d.]+)")]),
    mk("OpenLiteSpeed", [80, 7080], [(GET, r"OpenLiteSpeed", r"OpenLiteSpeed/([\d.]+)")]),
    mk("ASP.NET Development Server", [8080, 81], [(GET, r"ASP\.NET Development Server", None)]),
    mk("Puma (Ruby)", [3000, 9292], [(GET, r"Server: puma", r"puma\s+([\d.]+)")]),
    mk("Passenger (Phusion)", [80, 8080], [(GET, r"Phusion Passenger", r"Passenger\s+([\d.]+)")]),
    mk("Hypercorn", [8000], [(GET, r"hypercorn", r"hypercorn\s+([\d.]+)")]),
]

REMOTE_ADMIN = [
    mk("RDP (Standard Security)", [3389], [(NULL, r"Microsoft Terminal Services|RDP", None)]),
    mk("RDP with NLA", [3389], [("\x03\x00\x00\x13\x0e\xd0\x00\x00\x12\x34\x00\x02\x00\x08\x00\x02\x00\x00\x00", r"Microsoft|RDP", None)]),
    mk("RDP Gateway (TS Gateway)", [443], [("RDPGFX\r\n\r\n", r"RDG|RDP", None)]),
    mk("VNC RFB 3.3", [5900, 5901], [(NULL, r"RFB 003\.003", r"RFB ([\d.]+)")]),
    mk("VNC RFB 3.8", [5900], [(NULL, r"RFB 003\.008", r"RFB ([\d.]+)")]),
    mk("VNC RFB 4.1 (RealVNC)", [5900], [(NULL, r"RFB 004\.001", r"RFB ([\d.]+)")]),
    mk("VNC RFB 5.0", [5900], [(NULL, r"RFB 005\.000", r"RFB ([\d.]+)")]),
    mk("TigerVNC", [5900], [(NULL, r"RFB", r"RFB ([\d.]+)")]),
    mk("TightVNC", [5900], [(NULL, r"TightVNC|RFB", r"RFB ([\d.]+)")]),
    mk("VNC HTTP", [5800], [(GET, r"VNC", None)]),
    mk("Telnet (Linux login)", [23], [(NULL, r"login:|Ubuntu|Debian|CentOS|Welcome to", None)]),
    mk("Telnet (Router)", [23], [(NULL, r"User Access Verification|router|Cisco|Huawei|Password:", None)]),
    mk("Telnet (Windows)", [23], [(NULL, r"Microsoft|Windows", None)]),
    mk("Telnet (Serial Console)", [23, 2323], [(NULL, r"console|serial", None)]),
    mk("SSH 1.x", [22], [(NULL, r"SSH-1\.", r"SSH-1\.(\d+)-(\S+)")]),
    mk("SSH 2.0 (OpenSSH)", [22], [(NULL, r"SSH-2\.0-OpenSSH", r"OpenSSH_([\d.p]+)")]),
    mk("SSH 2.0 (Dropbear)", [22], [(NULL, r"SSH-2\.0-dropbear", r"dropbear_([\d.]+)")]),
    mk("SSH 2.0 (libssh)", [22], [(NULL, r"SSH-2\.0-libssh", r"libssh_([\d.]+)")]),
    mk("SSH 2.0 (PuTTY)", [22], [(NULL, r"SSH-2\.0-PuTTY", r"PuTTY_Release_([\d.]+)")]),
    mk("SSH on non-standard port", [2222, 22222], [(NULL, r"SSH-2\.0", r"SSH-2\.0-(\S+)")]),
    mk("IPMI (RMCP+)", [623], [("\x06\x00\xff\x06\x00\x00\x11\x00\x00\x00\x00\x00\x00\x00\x00", r"IPMI|AsfRmcp", None)]),
    mk("HP iLO 4", [17988, 443, 23], [(GET, r"iLO\s*4|HP-iLO-4", r"iLO\s*4?/?([\d.]+)")]),
    mk("HP iLO 5", [443, 17988], [(GET, r"iLO\s*5", r"iLO\s*5?/?([\d.]+)")]),
    mk("Dell iDRAC 7/8", [443, 5900, 22], [(GET, r"iDRAC", r"iDRAC[78]?/?([\d.]+)?")]),
    mk("Dell iDRAC 9", [443, 22], [(GET, r"iDRAC\.?9|Integrated Dell Remote", r"([\d.]+)")]),
    mk("Supermicro IPMI (ATEN)", [49152, 5900], [(GET, r"ATEN|Supermicro", r"ATEN_HTTP[^_]*_([\d.]+)")]),
    mk("IBM IMM", [443, 3900], [(GET, r"IMM|Integrated Management", None)]),
    mk("ASMB (ASUS)", [443, 623], [(GET, r"ASMB|ASUS", None)]),
    mk("Huawei iBMC", [443, 22], [(GET, r"iBMC|Huawei", None)]),
    mk("Lenovo XCC", [443, 22, 3900], [(GET, r"Lenovo XClarity Controller", r"([\d.]+)")]),
    mk("TeamViewer", [5938], [(NULL, r"TeamViewer", None)]),
    mk("AnyDesk", [7070], [(NULL, r"AnyDesk", None)]),
    mk("Radmin", [4899], [(NULL, r"Radmin", None)]),
    mk("Apple Remote Desktop", [3283, 5900], [(NULL, r"ARD|com\.apple", None)]),
]

IOT_ICS = [
    mk("Modbus TCP", [502], [("\x00\x01\x00\x00\x00\x06\x01\x03\x00\x00\x00\x01", r"Modbus|modbus", None)]),
    mk("Modbus TLS", [802], [(NULL, r"Modbus", None)]),
    mk("BACnet/IP", [47808], [("\x81\x0a\x00\x16\x01\x20\x01\x00\x08\x10\x00\x00\x00\x00", r"BACnet", None)]),
    mk("BACnet broadcast", [47808], [(NULL, r"BACnet", None)]),
    mk("MQTT 3.1", [1883], [("\x10\x0d\x00\x04MQTT\x04\x02\x00\x3c\x00\x00", r"MQTT", r"([\d.]+)")]),
    mk("MQTT 5.0", [1883, 8883], [("\x10\x0d\x00\x04MQTT\x05\x02\x00\x3c\x00\x00", r"MQTT", r"([\d.]+)")]),
    mk("MQTT over TLS", [8883], [(NULL, r"MQTT|mqtt", None)]),
    mk("MQTT (Mosquitto)", [1883], [(NULL, r"MQTT|mosquitto", r"mosquitto\s+([\d.]+)")]),
    mk("CoAP (UDP)", [5683], [(NULL, r"CoAP|coap", None)]),
    mk("CoAP over DTLS", [5684], [(NULL, r"CoAP", None)]),
    mk("DNP3 (TCP)", [20000], [("\x05\x64\x05\xc9\x04\x00\x00\x00\x00\x00", r"DNP3", None)]),
    mk("DNP3 (UDP)", [20000], [(NULL, r"DNP3", None)]),
    mk("S7comm", [102], [("\x03\x00\x00\x16\x11\xe0\x00\x00\x00\x01\x00\xc1\x02\x4d\x57\xc2\x02\x01\x00\xc0\x01\x0a", r"S7comm|s7", None)]),
    mk("S7comm Plus", [102], [("\x03\x00\x00\x16\x11\xe0\x00\x00\x00\x01\x00\xc1\x02\x01\x00\xc2\x02\x01\x00\xc0\x01\x0a", r"S7comm", None)]),
    mk("EtherNet/IP", [44818], [(NULL, r"EtherNet/IP|CIP", None)]),
    mk("EtherNet/IP (CIP)", [44818], [("\x65\x00\x04\x00\x00\x00\x00\x00", r"CIP|ENIP", None)]),
    mk("Omron FINS/TCP", [9600], [("\x46\x49\x4e\x53\x00\x00\x00\x18\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00", r"FINS|Omron", None)]),
    mk("MELSEC (Mitsubishi)", [5007], [(NULL, r"MELSEC|Mitsubishi", None)]),
    mk("Siemens S7-300/400 Web", [80, 8080], [(GET, r"Siemens|S7-", None)]),
    mk("Schneider M340/Quantum", [502, 80], [(GET, r"Schneider|Modicon", None)]),
    mk("GE SRTP", [18245], [(NULL, r"SRTP|GE", None)]),
    mk("Redlion Crimson", [789], [(NULL, r"Crimson", None)]),
    mk("Codesys", [2455, 1200], [(NULL, r"Codesys|CODESYS", None)]),
    mk("PCWorx", [1962], [(NULL, r"PCWorx", None)]),
    mk("Niagara Fox", [1911], [("FX/1.0|1911|fox a 0 - 1 fox h 0 - 1", r"fox|Niagara", r"fox ([\d.]+)")]),
    mk("IEC 104 (IEC 60870-5-104)", [2404], [("\x68\x04\x07\x00\x00\x00", r"IEC-104|APCI", None)]),
    mk("OPC UA Binary", [4840], [("HELO\x00\x00\x00\x00", r"OPC UA|OpcUa", None)]),
    mk("OPC UA Discovery", [4840], [(NULL, r"OPC UA", None)]),
    mk("TP-Link Kasa Smart Plug", [9999], [(NULL, r"Kasa|TP-Link", None)]),
    mk("Shelly IoT", [80], [(GET, r"Shelly", r"shelly[a-z0-9-]*")]),
    mk("Tasmota IoT", [80], [(GET, r"Tasmota|Sonoff", r"Tasmota\s+([\d.]+)")]),
    mk("ESPHome", [80, 6053], [(GET, r"ESPHome", r"ESPHome\s+v?([\d.]+)")]),
    mk("Hikvision RTSP", [554, 8000], [("DESCRIBE rtsp:// RTSP/1.0\r\nCSeq: 1\r\n\r\n", r"RTSP/1\.0|Hikvision", None)]),
    mk("ONVIF Camera", [80, 8899], [("POST /onvif/device_service HTTP/1.1\r\n\r\n", r"ONVIF|Device Service", None)]),
    mk("Moxa NPort", [4800, 950], [(NULL, r"Moxa|NPort", None)]),
    mk("WAGO PLC", [502, 80], [(GET, r"WAGO", None)]),
    mk("Beckhoff TwinCAT ADS", [48898], [(NULL, r"TwinCAT|ADS", None)]),
]

MAIL = [
    mk("SMTP (25, plain)", [25], [(NULL, r"220.*SMTP|220.*ESMTP", None)]),
    mk("SMTP ESMTP banner", [25, 587], [("EHLO probe\r\n", r"250[- ]", None)]),
    mk("SMTP (Postfix)", [25, 587], [(NULL, r"Postfix", r"Postfix")]),
    mk("SMTP (Exim)", [25, 587], [(NULL, r"Exim", r"Exim\s+([\d.]+)")]),
    mk("SMTP (Sendmail)", [25], [(NULL, r"Sendmail", r"Sendmail\s+([\d.]+/[\d.]+)")]),
    mk("SMTP (Microsoft Exchange)", [25, 587], [(NULL, r"Microsoft ESMTP MAIL", r"Version:\s*([\d.]+)")]),
    mk("SMTP (Haraka)", [25, 587], [(NULL, r"Haraka", r"Haraka")]),
    mk("SMTPS (465 implicit TLS)", [465], [(NULL, r"SMTP|ESMTP", None)]),
    mk("SMTP Submission (587 STARTTLS)", [587], [(NULL, r"220.*ESMTP|220.*ready", None)]),
    mk("SMTP Submission (2525 alternative)", [2525], [(NULL, r"220.*SMTP|220.*ESMTP", None)]),
    mk("SMTP Qmail", [25], [(NULL, r"qmail", None)]),
    mk("SMTP Zimbra", [25, 587], [(NULL, r"Zimbra", r"Zimbra")]),
    mk("POP3 (110, plain)", [110], [(NULL, r"\+OK.*POP3", None)]),
    mk("POP3 (Dovecot)", [110, 995], [(NULL, r"Dovecot.*POP3|Dovecot ready", None)]),
    mk("POP3 (Courier)", [110, 995], [(NULL, r"Courier", None)]),
    mk("POP3S (995 implicit TLS)", [995], [(NULL, r"POP3|POP", None)]),
    mk("IMAP (143, plain)", [143], [(NULL, r"\* OK.*IMAP", None)]),
    mk("IMAP (Dovecot)", [143, 993], [(NULL, r"Dovecot", r"Dovecot ready")]),
    mk("IMAP (Courier-IMAP)", [143, 993], [(NULL, r"Courier-IMAP", None)]),
    mk("IMAPS (993 implicit TLS)", [993], [(NULL, r"IMAP", None)]),
    mk("IMAP (Exchange)", [143, 993], [(NULL, r"Microsoft Exchange IMAP", None)]),
    mk("LMTP", [24], [(NULL, r"LMTP", None)]),
    mk("ManageSieve", [4190], [(NULL, r"Sieve", None)]),
]

FILE_SERVICE = [
    mk("FTP vsftpd", [21], [(NULL, r"vsftpd", r"vsftpd\s+([\d.]+)")]),
    mk("FTP ProFTPD", [21], [(NULL, r"ProFTPD", r"ProFTPD\s+([\d.]+)")]),
    mk("FTP Pure-FTPd", [21], [(NULL, r"Pure-FTPd", r"Pure-FTPd\s+([\d.]+)")]),
    mk("FTP FileZilla Server", [21], [(NULL, r"FileZilla", r"FileZilla\s+Server\s+([\d.]+)")]),
    mk("FTP Microsoft IIS", [21], [(NULL, r"Microsoft FTP Service", r"Microsoft FTP Service\s+\(Version\s+([\d.]+)\)")]),
    mk("FTPS (implicit TLS)", [990], [(NULL, r"FTP|FTP over TLS", None)]),
    mk("FTP Wu-FTPD", [21], [(NULL, r"wu-2\.", r"wu-2\.\d+\.\d+")]),
    mk("FTP glFTPd", [21], [(NULL, r"glFTPd", r"glFTPd\s+([\d.]+)")]),
    mk("SMB 2.x", [445], [(NULL, r"SMB 2|SMB2", None)]),
    mk("SMB 3.x", [445], [(NULL, r"SMB 3|SMB3", None)]),
    mk("Samba", [445, 139], [(NULL, r"Samba", r"Samba\s+([\d.]+)")]),
    mk("NFS v3/v4", [2049], [(NULL, r"NFS|nfs", None)]),
    mk("NFS over RPC (mountd)", [20048, 32767], [(NULL, r"mountd|rpc", None)]),
    mk("AFP (Apple Filing Protocol)", [548], [(NULL, r"AFP|AppleShare", None)]),
    mk("WebDAV (Apache)", [80, 443], [("OPTIONS / HTTP/1.0\r\n\r\n", r"DAV:\s*1", None)]),
    mk("WebDAV (IIS)", [80, 443], [("OPTIONS / HTTP/1.0\r\n\r\n", r"MS-Author-Via|DAV: 1, 2", None)]),
    mk("WebDAV (Nginx)", [80, 8080], [("PROPFIND / HTTP/1.0\r\n\r\n", r"207 Multi-Status|WebDAV", None)]),
    mk("Rsync daemon", [873], [(NULL, r"rsyncd", r"rsyncd\s+v?([\d.]+)")]),
    mk("MinIO S3", [9000], [(GET, r"MinIO", r"MinIO\s+RELEASE\.[\d-]+")]),
    mk("SeaweedFS S3", [8333, 9333], [(GET, r"SeaweedFS|S3", None)]),
    mk("GlusterFS", [24007], [(GET, r"Gluster", None)]),
    mk("Ceph RADOS Gateway", [7480, 8080], [(GET, r"radosgw|Ceph", None)]),
    mk("IPFS Gateway", [8080, 5001], [(GET, r"ipfs|go-ipfs", r"ipfs")]),
]

CACHE_MQ = [
    mk("Memcached (text protocol)", [11211], [("stats\r\n", r"STAT\s", None)]),
    mk("Memcached (binary)", [11211], [("\x80\x0a\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00", r"memcached", None)]),
    mk("Memcached UDP", [11211], [(NULL, r"memcached", None)]),
    mk("Memcached SASL", [11211], [(NULL, r"memcached", None)]),
    mk("Redis (unauthenticated)", [6379, 6380], [("PING\r\n", r"\+PONG", None)]),
    mk("Redis protected-mode", [6379], [(NULL, r"Redis is protected mode|DENIED", None)]),
    mk("Redis with password", [6379], [(NULL, r"NOAUTH|ERR operation not permitted", None)]),
    mk("Redis Sentinel", [26379], [("PING\r\n", r"\+PONG", None)]),
    mk("Redis Cluster Bus", [16379, 16380], [(NULL, r"Redis", None)]),
    mk("Redis on custom port", [6381], [("PING\r\n", r"\+PONG|-ERR", None)]),
    mk("KeyDB", [6379], [("PING\r\n", r"\+PONG", None)]),
    mk("DragonflyDB", [6379], [("PING\r\n", r"\+PONG", None)]),
    mk("RabbitMQ AMQP 0-9-1", [5672], [("AMQP\x00\x00\x09\x01", r"AMQP|PLAINSAS|Sasl", None)]),
    mk("RabbitMQ AMQP 1.0", [5671, 5672], [("AMQP\x00\x01\x00\x00", r"AMQP", None)]),
    mk("RabbitMQ Management (HTTP)", [15672], [(GET, r"RabbitMQ Management", r"([\d.]+)")]),
    mk("RabbitMQ HTTP API", [15672], [(GET, r"rabbitmq|overview", r'"rabbitmq_version":"([\d.]+)"')]),
    mk("RabbitMQ STOMP", [61613], [(NULL, r"STOMP|CONNECT", None)]),
    mk("RabbitMQ MQTT", [1883], [(NULL, r"MQTT", None)]),
    mk("RabbitMQ EPMD", [4369], [("names", r"rabbit|erlang", None)]),
    mk("RabbitMQ Dist Port", [25672], [(NULL, r"Erlang|epmd", None)]),
    mk("RabbitMQ TLS", [5671], [(NULL, r"AMQP", None)]),
    mk("ActiveMQ OpenWire", [61616], [("ActiveMQ\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00", r"ActiveMQ", r"([\d.]+)")]),
    mk("ActiveMQ STOMP", [61613], [("CONNECT\r\n\r\n\x00", r"STOMP|ActiveMQ", None)]),
    mk("ActiveMQ Web Console", [8161], [(GET, r"ActiveMQ", r"([\d.]+)")]),
    mk("ActiveMQ REST API", [8161], [(GET, r"ActiveMQ|api", None)]),
    mk("ActiveMQ Artemis", [61616, 8161], [(GET, r"Artemis|ActiveMQ", r"([\d.]+)")]),
    mk("Kafka (broker listener)", [9092], [("\x00\x00\x00\x12\x00\x03\x00\x00\x00\x00\x00\x00\x00\x03\x00\x09\x61\x70\x61\x63\x68\x65\x2f\x6b\x61\x66\x6b\x61", r"Kafka|kafka", r"([\d.]+)")]),
    mk("Kafka TLS", [9093], [(NULL, r"Kafka", None)]),
    mk("Kafka SASL", [9094], [(NULL, r"Kafka", None)]),
    mk("Kafka Connect REST", [8083], [(GET, r"Kafka Connect", r'"version":"([\d.]+)"')]),
    mk("Kafka REST Proxy", [8082], [(GET, r"Kafka Rest", r'"version":"([\d.]+)"')]),
    mk("Kafka Schema Registry", [8081], [(GET, r"Schema Registry", r'"version":"([\d.]+)"')]),
    mk("Zookeeper 3.5 (4lw disabled)", [2181], [("ruok\r\n", r"imok|ruok is not executed", None)]),
    mk("Zookeeper (4-letter words)", [2181], [("mntr\r\n", r"zk_version", r"zk_version\s+([\d.]+)")]),
    mk("Zookeeper Admin Server", [8080], [(GET, r"ZooKeeper", r"([\d.]+)")]),
    mk("Zookeeper TLS", [2182], [(NULL, r"Zookeeper", None)]),
    mk("NATS", [4222], [(NULL, r"NATS", r"NATS\s+server\s+v?([\d.]+)")]),
    mk("NATS Monitoring", [8222], [(GET, r"NATS", None)]),
    mk("NATS TLS", [4223], [(NULL, r"NATS", None)]),
    mk("EMQX MQTT Broker", [1883, 18083], [(GET, r"EMQX", r"EMQX\s*v?([\d.]+)")]),
    mk("Mosquitto Websocket", [9001], [(GET, r"MQTT|mosquitto", None)]),
    mk("VerneMQ", [1883, 8888], [(GET, r"VerneMQ", r"([\d.]+)")]),
]

CONTAINER = [
    mk("Docker API (unauthenticated)", [2375], [("GET /version HTTP/1.0\r\n\r\n", r"Docker/|ApiVersion", r'"ApiVersion":"([\d.]+)"')]),
    mk("Docker API (TLS)", [2376], [(NULL, r"Docker", None)]),
    mk("Docker Swarm", [2377], [(NULL, r"Swarm|docker", None)]),
    mk("Docker Registry v2", [5000], [("GET /v2/ HTTP/1.0\r\n\r\n", r"docker-registry|Docker-Distribution", r"Docker-Distribution-Api-Version:\s*registry/([\d.]+)")]),
    mk("containerd gRPC", [10010], [(NULL, r"containerd|grpc", None)]),
    mk("Kubernetes API (HTTP)", [8080], [("GET /version HTTP/1.0\r\n\r\n", r"kubernetes|Kubernetes", r'"gitVersion":"v([\d.]+)"')]),
    mk("Kubernetes API (HTTPS)", [6443], [(NULL, r"kubernetes", None)]),
    mk("Kubernetes kubelet", [10250, 10255], [("GET /pods HTTP/1.0\r\n\r\n", r"pods|Kind", None)]),
    mk("Kubernetes etcd client", [2379], [(NULL, r"etcd|grpc", None)]),
    mk("etcd v3 (gRPC)", [2380], [(NULL, r"etcd", None)]),
    mk("etcd metrics", [2381], [(GET, r"etcd", r"etcd.*?([\d.]+)")]),
    mk("Consul HTTP API", [8500, 8501], [("GET /v1/agent/self HTTP/1.0\r\n\r\n", r"Consul", r'"version":\s*"([\d.]+)"')]),
    mk("Consul Serf WAN", [8302], [(NULL, r"Consul|serf", None)]),
    mk("Consul LAN gossip", [8301], [(NULL, r"Consul|serf", None)]),
    mk("Nomad HTTP", [4646], [(GET, r"Nomad", r'"version":\s*"([\d.]+)"')]),
    mk("Nomad RPC", [4647], [(NULL, r"Nomad", None)]),
    mk("Portainer CE", [9000, 9443], [(GET, r"Portainer", r"([\d.]+)")]),
    mk("Rancher API", [80, 443], [(GET, r"Rancher", r'"Version":\s*"?([\d.v]+)')]),
    mk("Harbor Registry", [443, 80], [(GET, r"Harbor", r"v([\d.]+)")]),
    mk("Kubelet cAdvisor", [4194], [(GET, r"cadvisor|kubernetes", None)]),
    mk("CRI-O", [2375], [(NULL, r"cri-o", None)]),
    mk("Podman API", [8080], [(NULL, r"podman", None)]),
]

MONITORING = [
    mk("Prometheus PushGateway", [9091], [(GET, r"Pushgateway", r"([\d.]+)")]),
    mk("Prometheus Alertmanager", [9093], [(GET, r"Alertmanager", r"([\d.]+)")]),
    mk("Grafana (HTTPS)", [3443], [(GET, r"Grafana", None)]),
    mk("Zabbix Server", [10051], [(NULL, r"Zabbix", None)]),
    mk("Zabbix Proxy", [10052], [(NULL, r"Zabbix", None)]),
    mk("Zabbix Agent 2", [10050], [(NULL, r"ZBXD", None)]),
    mk("Nagios CGI", [80], [(GET, r"Nagios", r"Nagios\s+Core\s+([\d.]+)")]),
    mk("Centreon", [80, 443], [(GET, r"Centreon", None)]),
    mk("Icinga", [80, 5665], [(GET, r"Icinga", r"Icinga\s+([\d.]+)")]),
    mk("Icinga 2 API", [5665], [(GET, r"Icinga", r"([\d.]+)")]),
    mk("SNMP v1/v2c (UDP)", [161], [(NULL, r"SNMP", None)]),
    mk("SNMP Trap (UDP)", [162], [(NULL, r"SNMP", None)]),
    mk("SNMP over TLS/DTLS", [10161, 10162], [(NULL, r"SNMP", None)]),
    mk("JMX Remote (Java)", [8686, 9999], [("GET / HTTP/1.0\r\n\r\n", r"jmx|rmi", None)]),
    mk("Java RMI Registry", [1099], [(NULL, r"rmi|Java", None)]),
    mk("Netdata", [19999], [(GET, r"netdata", r"netdata\s+v?([\d.]+)")]),
    mk("cAdvisor", [8080, 4194], [(GET, r"cadvisor", None)]),
    mk("node_exporter", [9100], [(GET, r"node_exporter", r"([\d.]+)")]),
    mk("blackbox_exporter", [9115], [(GET, r"blackbox_exporter", r"([\d.]+)")]),
    mk("mysqld_exporter", [9104], [(GET, r"mysqld_exporter", r"([\d.]+)")]),
    mk("Datadog Agent", [8125, 17123], [(NULL, r"datadog|DogStatsD", None)]),
    mk("Graphite (Carbon)", [2003, 2004], [(NULL, r"carbon|graphite", None)]),
    mk("Graphite Web", [8080], [(GET, r"Graphite", None)]),
    mk("OpenTSDB", [4242], [(GET, r"OpenTSDB", r"([\d.]+)")]),
    mk("VictoriaMetrics", [8428], [(GET, r"VictoriaMetrics", r"VictoriaMetrics-([\d.]+)")]),
    mk("Thanos", [10902], [(GET, r"Thanos", r"([\d.]+)")]),
    mk("Jaeger UI", [16686], [(GET, r"Jaeger", None)]),
    mk("Zipkin", [9411], [(GET, r"Zipkin", None)]),
    mk("Cockpit Web Console", [9090], [(GET, r"cockpit|Cockpit", None)]),
    mk("Webmin", [10000], [(GET, r"Webmin", r"Webmin\s+([\d.]+)")]),
    mk("Plesk", [8443, 8880], [(GET, r"Plesk", r"Plesk(?:Obsidian|Onyx)?\s*v?([\d.]+)")]),
    mk("cPanel", [2082, 2083, 2087], [(GET, r"cPanel", r"cPanel\s+v?([\d.]+)")]),
    mk("DirectAdmin", [2222], [(GET, r"DirectAdmin", None)]),
]

OTHERS = [
    mk("DNS (recursive resolver)", [53], [(NULL, r"DNS|domain", None)]),
    mk("DNS (authoritative)", [53], [(NULL, r"DNS", None)]),
    mk("DNS over TLS", [853], [(NULL, r"DNS", None)]),
    mk("DNS over HTTPS", [443], [("GET /dns-query HTTP/1.0\r\n\r\n", r"dns-query|DoH", None)]),
    mk("BIND9 DNS", [53], [(NULL, r"BIND", r"BIND\s+([\d.]+)")]),
    mk("dnsmasq DNS", [53], [(NULL, r"dnsmasq", r"dnsmasq-([\d.]+)")]),
    mk("PowerDNS", [53, 8081], [(GET, r"PowerDNS", r"PowerDNS Authoritative Server\s+([\d.]+)")]),
    mk("NTP (UDP)", [123], [(NULL, r"NTP|ntpd", None)]),
    mk("NTP (chrony)", [323], [(NULL, r"chrony|ntp", None)]),
    mk("NTP (ntpd)", [123], [(NULL, r"ntpd", r"ntpd\s+([\d.]+)")]),
    mk("LDAP (plain)", [389], [(NULL, r"LDAP|ldap", None)]),
    mk("LDAPS", [636], [(NULL, r"LDAP", None)]),
    mk("LDAP Global Catalog", [3268, 3269], [(NULL, r"LDAP", None)]),
    mk("389 Directory Server", [389, 636], [(NULL, r"389 Directory|LDAP", None)]),
    mk("Kerberos KDC", [88], [(NULL, r"Kerberos", None)]),
    mk("Kerberos kpasswd", [464], [(NULL, r"Kerberos", None)]),
    mk("SIP (UDP/TCP)", [5060, 5061], [("OPTIONS sip:probe SIP/2.0\r\nVia: SIP/2.0/TCP\r\n\r\n", r"SIP/2\.0", None)]),
    mk("SIP over TLS", [5061], [(NULL, r"SIP", None)]),
    mk("Asterisk (SIP)", [5060, 5038], [(NULL, r"Asterisk", r"Asterisk/([\d.]+)")]),
    mk("FreeSWITCH", [5060, 8021], [(NULL, r"FreeSWITCH", r"FreeSWITCH.*\(?([\d.]+)")]),
    mk("H.323", [1720], [(NULL, r"H\.323|Q\.931", None)]),
    mk("MSRPC Endpoint Mapper", [135], [(NULL, r"MSRPC|RPC", None)]),
    mk("NetBIOS Name Service (UDP)", [137], [(NULL, r"NetBIOS", None)]),
    mk("NetBIOS Datagram (UDP)", [138], [(NULL, r"NetBIOS", None)]),
    mk("MQTT over WebSocket", [9001], [(GET, r"MQTT|websocket", None)]),
    mk("XMPP Client (5222)", [5222], [(NULL, r"XMPP|jabber", None)]),
    mk("XMPP Server (5269)", [5269], [(NULL, r"XMPP|jabber", None)]),
    mk("XMPP over TLS", [5223], [(NULL, r"XMPP", None)]),
    mk("rpcbind/portmapper", [111], [(NULL, r"rpcbind|portmap", None)]),
    mk("Whois", [43], [(NULL, r"Whois|whois", None)]),
    mk("Syslog TLS", [6514], [(NULL, r"syslog", None)]),
    mk("IKE (Internet Key Exchange)", [500, 4500], [(NULL, r"IKE|ISAKMP", None)]),
    mk("SOCKS5 Proxy", [1080], [("\x05\x01\x00", r"\x05", None)]),
    mk("HTTP Proxy (squid)", [3128], [(GET, r"Squid|Via: 1\.1", r"Squid/([\d.]+)")]),
    mk("Tor (SOCKS)", [9050], [("\x05\x01\x00", r"\x05", None)]),
    mk("Tor Control", [9051], [(NULL, r"Tor", None)]),
    mk("Shadowsocks", [8388], [(NULL, r"shadowsocks", None)]),
    mk("WireGuard (UDP)", [51820], [(NULL, r"WireGuard", None)]),
    mk("OpenVPN (UDP)", [1194], [(NULL, r"OpenVPN", None)]),
    mk("SOCKS4 Proxy", [1080], [(NULL, r"SOCKS", None)]),
]

ALL_NEW = {
    "数据库": DATABASES,
    "Web中间件": WEB_MIDDLEWARE,
    "远程管理": REMOTE_ADMIN,
    "物联网工控": IOT_ICS,
    "邮件服务": MAIL,
    "文件服务": FILE_SERVICE,
    "缓存消息": CACHE_MQ,
    "容器编排": CONTAINER,
    "监控管理": MONITORING,
    "其他": OTHERS,
}


def validate_entry(entry):
    name = entry.get("name")
    ports = entry.get("ports")
    probes = entry.get("probes")
    if not name or not isinstance(name, str):
        raise ValueError(f"指纹缺少 name: {entry}")
    if not ports or not all(isinstance(p, int) and 0 < p < 65536 for p in ports):
        raise ValueError(f"端口非法: {name}: {ports}")
    if not probes:
        raise ValueError(f"缺少 probes: {name}")
    for p in probes:
        re.compile(p["match"])  # 非法正则直接抛错
        if p.get("extract"):
            re.compile(p["extract"])
    required = entry.get("required", 1)
    if not (1 <= required <= len(probes)):
        raise ValueError(f"required 非法: {name}: required={required}, probes={len(probes)}")


def resolve_data_file():
    """只读定位引擎 data 目录下的指纹文件（scripts 的上一级即引擎根目录）"""
    engine_dir = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    return os.path.join(engine_dir, "data", "service_fingerprints.json")


def main():
    with open(resolve_data_file(), "r", encoding="utf-8") as f:
        data = json.load(f)
    existing = data.get("services", [])
    print(f"现有指纹: {len(existing)} 条", file=sys.stderr)

    seen = set()
    for svc in existing:
        for port in svc.get("ports", []):
            seen.add((svc.get("name", "").lower(), port))

    added, skipped_dup, skipped_bad = [], [], []
    for category, entries in ALL_NEW.items():
        cat_count = 0
        for entry in entries:
            try:
                validate_entry(entry)
            except (ValueError, re.error) as e:
                skipped_bad.append(str(e))
                continue
            pairs = {(entry["name"].lower(), p) for p in entry["ports"]}
            new_ports = sorted(p for n, p in pairs if (n, p) not in seen)
            if not new_ports:
                skipped_dup.append((entry["name"], entry["ports"]))
                continue
            entry = dict(entry)
            entry["ports"] = new_ports
            seen |= pairs
            added.append(entry)
            cat_count += 1
        print(f"  {category}: +{cat_count}", file=sys.stderr)

    existing.extend(added)
    # 兜底去重（防止旧数据里本就有重复）
    final, final_seen = [], set()
    dup_removed = 0
    for svc in existing:
        pairs = {(svc["name"].lower(), p) for p in svc["ports"]}
        new_ports = sorted(p for n, p in pairs if (n, p) not in final_seen)
        if not new_ports:
            dup_removed += 1
            continue
        if len(new_ports) != len(svc["ports"]):
            svc = dict(svc)
            svc["ports"] = new_ports
        final_seen |= {(svc["name"].lower(), p) for p in new_ports}
        final.append(svc)

    print(f"新增: {len(added)} 条, 跳过重复: {len(skipped_dup)}, 跳过非法: {len(skipped_bad)}, 旧数据去重删除: {dup_removed}", file=sys.stderr)
    print(f"总计: {len(final)} 条", file=sys.stderr)
    if skipped_bad:
        print("非法条目:", file=sys.stderr)
        for s in skipped_bad:
            print("  -", s, file=sys.stderr)

    json.dump({"services": final}, sys.stdout, ensure_ascii=False, indent=2)
    return 0 if len(final) >= 500 else 1


if __name__ == "__main__":
    sys.exit(main())
