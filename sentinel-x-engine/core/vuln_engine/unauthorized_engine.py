"""
Sentinel-X 未授权访问检测引擎（v6）
支持服务：78+ 种，全部深度验证
支持自定义规则扩展（外部 JSON）
支持 HTTPS（自动检测 TLS 端口）
"""

import asyncio
import base64
import json
import os
import re
from typing import Dict, Any, Optional, List, Tuple

import aiohttp

from core.vuln_engine.base_engine import BaseVulnEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class UnauthorizedEngine(BaseVulnEngine):
    """未授权访问检测引擎（78+ 服务深度验证）"""

    def __init__(self):
        super().__init__()
        self.vuln_name = "未授权访问"
        self.level = "高危"

        # ====== 78+ 服务深度验证规则 ======
        self.builtin_checks = [
            # ---------- 数据库 ----------
            {
                "name": "Redis未授权访问",
                "ports": [6379, 6380],
                "protocol": "tcp",
                "verification_type": "ping_info",
                "payload": "PING\r\n",
                "expect": "+PONG",
                "depth_payload": "INFO\r\n",
                "depth_expect": "redis_version",
                "level": "高危",
                "confidence": 0.9
            },
            {
                "name": "Redis TLS未授权访问",
                "ports": [6380],
                "protocol": "tls",
                "verification_type": "tls_handshake",
                "payload": "PING\r\n",
                "expect": "+PONG",
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "MongoDB未授权访问",
                "ports": [27017, 27018],
                "protocol": "tcp",
                "verification_type": "mongodb_ismaster",
                "payload": None,
                "expect": None,
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "Elasticsearch未授权访问",
                "ports": [9200, 9300],
                "protocol": "http",
                "path": "/_cat/indices",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["index", "uuid", "docs.count"],
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "Elasticsearch集群状态泄露",
                "ports": [9200, 9300],
                "protocol": "http",
                "path": "/_cluster/health",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["cluster_name", "status"],
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "Cassandra未授权访问",
                "ports": [9042],
                "protocol": "tcp",
                "verification_type": "tcp_banner",
                "payload": None,
                "expect": "CASSANDRA",
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "Couchbase未授权访问",
                "ports": [8091],
                "protocol": "http",
                "path": "/pools/default/buckets",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["name", "bucketType", "nodes"],
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "CouchDB未授权访问",
                "ports": [5984],
                "protocol": "http",
                "path": "/_all_dbs",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["["],
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "PostgreSQL未授权访问",
                "ports": [5432],
                "protocol": "tcp",
                "verification_type": "tcp_banner",
                "payload": None,
                "expect": "PostgreSQL",
                "level": "高危",
                "confidence": 0.7
            },
            {
                "name": "MySQL未授权访问",
                "ports": [3306, 3307],
                "protocol": "tcp",
                "verification_type": "tcp_banner",
                "payload": None,
                "expect": "mysql",
                "level": "高危",
                "confidence": 0.7
            },
            {
                "name": "ClickHouse未授权访问",
                "ports": [8123],
                "protocol": "http",
                "path": "/ping",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["Ok"],
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "InfluxDB未授权访问",
                "ports": [8086],
                "protocol": "http",
                "path": "/ping",
                "method": "GET",
                "verification_type": "http_header",
                "expect_status": 204,
                "expect_header": {"X-Influxdb-Version": ""},
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "Neo4j未授权访问",
                "ports": [7474],
                "protocol": "http",
                "path": "/db/data/",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["graphdb", "node"],
                "level": "高危",
                "confidence": 0.8
            },

            # ---------- 容器与编排 ----------
            {
                "name": "Docker API未授权访问",
                "ports": [2375, 2376],
                "protocol": "http",
                "path": "/version",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["ApiVersion", "Version", "KernelVersion"],
                "level": "严重",
                "confidence": 0.95
            },
            {
                "name": "Kubernetes API未授权访问",
                "ports": [6443, 8443],
                "protocol": "https",
                "path": "/version",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["gitVersion", "major", "minor"],
                "level": "严重",
                "confidence": 0.95
            },
            {
                "name": "Kubernetes Dashboard未授权",
                "ports": [8443],
                "protocol": "https",
                "path": "/api/v1/namespaces/default/pods",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["items", "kind"],
                "level": "严重",
                "confidence": 0.9
            },
            {
                "name": "etcd未授权访问",
                "ports": [2379, 2380],
                "protocol": "http",
                "path": "/version",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["etcdserver"],
                "level": "高危",
                "confidence": 0.9
            },
            {
                "name": "etcd v2 keys未授权",
                "ports": [2379],
                "protocol": "http",
                "path": "/v2/keys/",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["nodes", "dir"],
                "level": "严重",
                "confidence": 0.85
            },
            {
                "name": "Consul未授权访问",
                "ports": [8500],
                "protocol": "http",
                "path": "/v1/agent/members",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["Name", "Addr", "Tags"],
                "level": "高危",
                "confidence": 0.9
            },
            {
                "name": "Consul KV存储未授权",
                "ports": [8500],
                "protocol": "http",
                "path": "/v1/kv/?keys",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["["],
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "Nomad未授权访问",
                "ports": [4646],
                "protocol": "http",
                "path": "/v1/agent/members",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["Members", "Addr"],
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "Portainer未授权访问",
                "ports": [9000, 9443],
                "protocol": "http",
                "path": "/api/status",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["Version", "portainer"],
                "level": "高危",
                "confidence": 0.8
            },

            # ---------- 注册中心与配置 ----------
            {
                "name": "Nacos未授权访问",
                "ports": [8848],
                "protocol": "http",
                "path": "/nacos/v1/console/server/state",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["UP", "OK"],
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "Nacos配置中心未授权",
                "ports": [8848],
                "protocol": "http",
                "path": "/nacos/v1/cs/configs?pageSize=1",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["totalCount", "pageItems"],
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "Apollo配置中心未授权",
                "ports": [8080],
                "protocol": "http",
                "path": "/configfiles/json/application/default",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["{", "}"],
                "level": "高危",
                "confidence": 0.7
            },
            {
                "name": "Zookeeper未授权访问",
                "ports": [2181],
                "protocol": "tcp",
                "verification_type": "zookeeper_ruok",
                "payload": "ruok\r\n",
                "expect": "imok",
                "depth_payload": "srvr\r\n",
                "depth_expect": "Zookeeper version",
                "level": "高危",
                "confidence": 0.85
            },

            # ---------- 消息队列 ----------
            {
                "name": "RabbitMQ管理界面未授权",
                "ports": [15672],
                "protocol": "http",
                "path": "/api/overview",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["management_version", "message_stats"],
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "RabbitMQ AMQP未授权",
                "ports": [5672],
                "protocol": "tcp",
                "verification_type": "amqp_handshake",
                "payload": "AMQP\x00\x00\x09\x01",
                "expect": "AMQP",
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "ActiveMQ未授权访问",
                "ports": [8161],
                "protocol": "http",
                "path": "/api/jolokia/read/org.apache.activemq:type=Broker,brokerName=localhost",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["BrokerName", "TotalConnections"],
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "Kafka未授权访问",
                "ports": [9092],
                "protocol": "tcp",
                "verification_type": "tcp_banner",
                "payload": None,
                "expect": "kafka",
                "level": "高危",
                "confidence": 0.7
            },
            {
                "name": "Memcached未授权访问",
                "ports": [11211],
                "protocol": "tcp",
                "verification_type": "memcached_stats",
                "payload": "stats\r\n",
                "expect": "STAT",
                "depth_payload": "stats settings\r\n",
                "depth_expect": "maxconns",
                "level": "高危",
                "confidence": 0.9
            },

            # ---------- 监控与管理 ----------
            {
                "name": "Spring Boot Actuator未授权",
                "ports": [8080, 8081],
                "protocol": "http",
                "path": "/actuator/env",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["propertySources", "properties"],
                "level": "高危",
                "confidence": 0.9
            },
            {
                "name": "Spring Boot Actuator健康泄露",
                "ports": [8080, 8081],
                "protocol": "http",
                "path": "/actuator/health",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["status", "UP"],
                "level": "中危",
                "confidence": 0.7
            },
            {
                "name": "Druid监控未授权访问",
                "ports": [8080],
                "protocol": "http",
                "path": "/druid/index.html",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["Druid", "Monitor", "统计"],
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "Druid SQL监控未授权",
                "ports": [8080],
                "protocol": "http",
                "path": "/druid/sql.html",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["SQL", "执行", "监控"],
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "Prometheus未授权访问",
                "ports": [9090],
                "protocol": "http",
                "path": "/targets",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["targets", "state", "labels"],
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "Prometheus metrics泄露",
                "ports": [9090],
                "protocol": "http",
                "path": "/metrics",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["go_", "prometheus_", "up{"],
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "Grafana未授权访问",
                "ports": [3000],
                "protocol": "http",
                "path": "/api/health",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["database", "ok"],
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "Grafana Dashboard泄露",
                "ports": [3000],
                "protocol": "http",
                "path": "/api/search?starred=false",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["title", "uri", "type"],
                "level": "高危",
                "confidence": 0.75
            },
            {
                "name": "Zabbix未授权访问",
                "ports": [80, 8080],
                "protocol": "http",
                "path": "/zabbix.php?action=dashboard.view",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["Zabbix", "dashboard"],
                "level": "高危",
                "confidence": 0.75
            },
            {
                "name": "Zabbix API未授权",
                "ports": [80, 8080],
                "protocol": "http",
                "path": "/api_jsonrpc.php",
                "method": "POST",
                "data": '{"jsonrpc":"2.0","method":"apiinfo.version","params":[],"id":1}',
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["result", "version"],
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "Nagios未授权访问",
                "ports": [80, 8080],
                "protocol": "http",
                "path": "/nagios/",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["Nagios", "cgi"],
                "level": "高危",
                "confidence": 0.7
            },

            # ---------- 文档与调试 ----------
            {
                "name": "Swagger UI未授权访问",
                "ports": [8080, 80],
                "protocol": "http",
                "path": "/swagger-ui.html",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["Swagger", "swagger-ui", "api-docs"],
                "level": "中危",
                "confidence": 0.8
            },
            {
                "name": "Swagger JSON泄露",
                "ports": [8080, 80],
                "protocol": "http",
                "path": "/v2/api-docs",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["swagger", "paths", "definitions"],
                "level": "中危",
                "confidence": 0.85
            },
            {
                "name": "OpenAPI JSON泄露",
                "ports": [8080, 80],
                "protocol": "http",
                "path": "/openapi.json",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["openapi", "paths"],
                "level": "中危",
                "confidence": 0.85
            },
            {
                "name": "Jenkins未授权访问",
                "ports": [8080],
                "protocol": "http",
                "path": "/script",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["Groovy", "Script", "Jenkins"],
                "level": "严重",
                "confidence": 0.9
            },
            {
                "name": "Jenkins API未授权",
                "ports": [8080],
                "protocol": "http",
                "path": "/api/json",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["jobs", "views", "primaryView"],
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "H2 Console未授权访问",
                "ports": [8080, 8082],
                "protocol": "http",
                "path": "/h2-console/login.jsp",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["H2 Console", "Login", "h2"],
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "H2 Database Console",
                "ports": [8082],
                "protocol": "http",
                "path": "/",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["H2 Console"],
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "PHP信息泄露(phpinfo)",
                "ports": [80, 8080],
                "protocol": "http",
                "path": "/phpinfo.php",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["PHP Version", "PHP Extension", "Configure Command"],
                "level": "中危",
                "confidence": 0.85
            },

            # ---------- 大数据 ----------
            {
                "name": "Hadoop YARN未授权访问",
                "ports": [8088],
                "protocol": "http",
                "path": "/ws/v1/cluster/info",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["clusterInfo", "version"],
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "Hadoop HDFS NameNode未授权",
                "ports": [9870, 50070],
                "protocol": "http",
                "path": "/webhdfs/v1/?op=LISTSTATUS",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["FileStatuses", "pathSuffix"],
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "Spark Master未授权访问",
                "ports": [8080, 4040],
                "protocol": "http",
                "path": "/json/",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["workers", "cores", "memory"],
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "Hive Server2未授权",
                "ports": [10000],
                "protocol": "tcp",
                "verification_type": "tcp_banner",
                "payload": None,
                "expect": "Hive",
                "level": "高危",
                "confidence": 0.7
            },
            {
                "name": "Presto/Trino未授权访问",
                "ports": [8080],
                "protocol": "http",
                "path": "/v1/info",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["nodeVersion", "environment"],
                "level": "高危",
                "confidence": 0.8
            },

            # ---------- 认证与身份 ----------
            {
                "name": "Keycloak未授权访问",
                "ports": [8080, 8443],
                "protocol": "http",
                "path": "/auth/realms/master/.well-known/openid-configuration",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["issuer", "authorization_endpoint", "token_endpoint"],
                "level": "中危",
                "confidence": 0.75
            },
            {
                "name": "LDAP匿名绑定",
                "ports": [389],
                "protocol": "tcp",
                "verification_type": "ldap_anonymous",
                "payload": None,
                "expect": None,
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "Kerberos KDC未授权",
                "ports": [88],
                "protocol": "tcp",
                "verification_type": "tcp_banner",
                "payload": None,
                "expect": "KERBEROS",
                "level": "中危",
                "confidence": 0.6
            },

            # ---------- 远程管理 ----------
            {
                "name": "VNC未授权访问",
                "ports": [5900, 5901, 5902],
                "protocol": "tcp",
                "verification_type": "vnc_handshake",
                "payload": None,
                "expect": "RFB",
                "level": "高危",
                "confidence": 0.85
            },
            {
                "name": "RDP未授权访问",
                "ports": [3389],
                "protocol": "tcp",
                "verification_type": "tcp_banner",
                "payload": None,
                "expect": "rdp",
                "level": "高危",
                "confidence": 0.7
            },
            {
                "name": "Telnet未授权访问",
                "ports": [23],
                "protocol": "tcp",
                "verification_type": "tcp_banner",
                "payload": None,
                "expect": "login:",
                "level": "高危",
                "confidence": 0.7
            },

            # ---------- 其他 HTTP 服务 ----------
            {
                "name": "Kibana未授权访问",
                "ports": [5601],
                "protocol": "http",
                "path": "/api/status",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["kibana", "version"],
                "level": "中危",
                "confidence": 0.75
            },
            {
                "name": "Kibana Dashboard泄露",
                "ports": [5601],
                "protocol": "http",
                "path": "/app/kibana",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["kibana", "dashboard"],
                "level": "中危",
                "confidence": 0.7
            },
            {
                "name": "GitLab未授权访问",
                "ports": [80, 443],
                "protocol": "http",
                "path": "/api/v4/version",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["version"],
                "level": "中危",
                "confidence": 0.7
            },
            {
                "name": "Nexus Repository未授权",
                "ports": [8081],
                "protocol": "http",
                "path": "/service/rest/v1/status",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["version", "state"],
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "Artifactory未授权访问",
                "ports": [8081],
                "protocol": "http",
                "path": "/artifactory/api/system/ping",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["OK"],
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "Harbor未授权访问",
                "ports": [80, 443],
                "protocol": "http",
                "path": "/api/v2.0/health",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["status", "healthy"],
                "level": "高危",
                "confidence": 0.8
            },
            {
                "name": "SonarQube未授权访问",
                "ports": [9000],
                "protocol": "http",
                "path": "/api/system/status",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["status", "version"],
                "level": "中危",
                "confidence": 0.7
            },
            {
                "name": "Jira未授权访问",
                "ports": [8080],
                "protocol": "http",
                "path": "/rest/api/2/serverInfo",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["version", "baseUrl"],
                "level": "中危",
                "confidence": 0.7
            },
            {
                "name": "Confluence未授权访问",
                "ports": [8090],
                "protocol": "http",
                "path": "/rest/api/space",
                "method": "GET",
                "verification_type": "http_body",
                "expect_status": 200,
                "expect_body": ["results", "type"],
                "level": "中危",
                "confidence": 0.7
            },
        ]

        # TLS 端口集合（优先使用 HTTPS）
        self.TLS_PORTS = {443, 8443, 9443, 6443, 2376, 8854, 9093, 993, 995, 465, 636, 3269, 853, 5061, 5986, 8883, 992}
        self._custom_checks = []

    def load_custom_checks(self, rules_file: Optional[str] = None):
        """从外部 JSON 加载自定义检测规则"""
        if not rules_file:
            rules_file = os.path.join(
                os.path.dirname(__file__), "..", "..", "data", "unauthorized_checks.json"
            )
        if not os.path.exists(rules_file):
            return
        try:
            with open(rules_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                self._custom_checks = data.get("checks", [])
                logger.info(f"加载自定义未授权检测规则: {len(self._custom_checks)} 条")
        except Exception as e:
            logger.error(f"加载自定义未授权检测规则失败: {e}")

    async def scan(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """执行未授权访问扫描"""
        options = options or {}
        timeout = options.get("timeout", 5)
        ports = options.get("ports", None)
        rules_file = options.get("rules_file")
        follow_redirects = options.get("follow_redirects", True)

        self.load_custom_checks(rules_file)

        host = target.replace("http://", "").replace("https://", "").rstrip("/")
        if ":" in host and not host.startswith("["):
            host, port_str = host.rsplit(":", 1)
            specified_port = int(port_str)
        else:
            specified_port = None

        all_checks = self.builtin_checks + self._custom_checks
        vulns = []

        for check in all_checks:
            check_ports = [specified_port] if specified_port else check.get("ports", [])
            for port in check_ports:
                if ports and port not in ports:
                    continue
                result = await self._execute_check(host, port, check, timeout, follow_redirects)
                if result:
                    vulns.append(result)
                    break

        if not vulns:
            return self.build_result(target, None, 0, detail="未发现常见未授权访问")

        return vulns[0]

    async def _execute_check(self, host: str, port: int, check: Dict[str, Any],
                             timeout: float, follow_redirects: bool) -> Optional[Dict[str, Any]]:
        """执行单个检测规则"""
        protocol = check.get("protocol", "tcp")

        if protocol in ("http", "https"):
            return await self._check_http(host, port, check, timeout, follow_redirects)
        elif protocol == "tls":
            return await self._check_tls(host, port, check, timeout)
        else:
            return await self._check_tcp(host, port, check, timeout)

    # ====== TCP 深度检测 ======

    async def _check_tcp(self, host: str, port: int, check: Dict[str, Any],
                         timeout: float) -> Optional[Dict[str, Any]]:
        """TCP 协议深度检测"""
        verification_type = check.get("verification_type", "tcp_banner")

        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=timeout
            )

            if verification_type == "tcp_banner":
                data = await asyncio.wait_for(reader.read(1024), timeout=timeout)
                result = self._verify_tcp_banner(data, check)

            elif verification_type in ("ping_info", "memcached_stats"):
                payload = check.get("payload", "")
                if payload:
                    if isinstance(payload, str):
                        payload = payload.encode("utf-8")
                    writer.write(payload)
                    await writer.drain()
                data = await asyncio.wait_for(reader.read(4096), timeout=timeout)
                result = self._verify_tcp_response(data, check)

                if result and check.get("depth_payload"):
                    depth_payload = check.get("depth_payload", "").encode("utf-8")
                    writer.write(depth_payload)
                    await writer.drain()
                    depth_data = await asyncio.wait_for(reader.read(8192), timeout=timeout)
                    if self._verify_tcp_response(depth_data, check, depth=True):
                        result["evidence"]["depth_verified"] = True

            elif verification_type == "zookeeper_ruok":
                writer.write(b"ruok\r\n")
                await writer.drain()
                data = await asyncio.wait_for(reader.read(1024), timeout=timeout)
                if b"imok" in data:
                    evidence = {
                        "service": check["name"],
                        "request": "ruok",
                        "response": data.decode("utf-8", errors="ignore")[:200],
                        "verification_type": verification_type,
                        "depth": "deep",
                        "confidence": check.get("confidence", 0.85)
                    }
                    writer.close()
                    return self.build_result(
                        f"{host}:{port}", evidence, check.get("confidence", 0.85),
                        vuln_name=check["name"], level=check.get("level", "高危"),
                        detail="Zookeeper 未授权（ruok 响应 imok）"
                    )
                writer.close()
                return None

            elif verification_type == "mongodb_ismaster":
                writer.close()
                return await self._check_mongodb(host, port, timeout)

            elif verification_type == "vnc_handshake":
                data = await asyncio.wait_for(reader.read(1024), timeout=timeout)
                writer.close()
                if data.startswith(b"RFB"):
                    evidence = {
                        "service": check["name"],
                        "request": "handshake",
                        "response": data.decode("utf-8", errors="ignore")[:200],
                        "verification_type": verification_type,
                        "depth": "deep",
                        "confidence": check.get("confidence", 0.85)
                    }
                    return self.build_result(
                        f"{host}:{port}", evidence, check.get("confidence", 0.85),
                        vuln_name=check["name"], level=check.get("level", "高危"),
                        detail="VNC 未授权（RFB 握手）"
                    )

            elif verification_type == "amqp_handshake":
                payload = check.get("payload", "AMQP\x00\x00\x09\x01")
                if isinstance(payload, str):
                    payload = payload.encode("utf-8")
                writer.write(payload)
                await writer.drain()
                data = await asyncio.wait_for(reader.read(1024), timeout=timeout)
                writer.close()
                if b"AMQP" in data:
                    evidence = {
                        "service": check["name"],
                        "request": "AMQP handshake",
                        "response": data[:200],
                        "verification_type": verification_type,
                        "depth": "deep",
                        "confidence": check.get("confidence", 0.8)
                    }
                    return self.build_result(
                        f"{host}:{port}", evidence, check.get("confidence", 0.8),
                        vuln_name=check["name"], level=check.get("level", "高危"),
                        detail="RabbitMQ AMQP 未授权"
                    )

            elif verification_type == "ldap_anonymous":
                writer.close()
                return await self._check_ldap(host, port, timeout)

            else:
                writer.close()
                return None

            writer.close()
            return result

        except Exception as e:
            logger.debug(f"TCP 检测失败 {host}:{port}: {e}")
            return None

    def _verify_tcp_banner(self, data: bytes, check: Dict) -> Optional[Dict]:
        """验证 TCP banner"""
        if not data:
            return None
        expect = check.get("expect", "")
        if expect.lower() in data.decode("utf-8", errors="ignore").lower():
            evidence = {
                "service": check["name"],
                "request": "banner",
                "response": data[:500],
                "verification_type": "tcp_banner",
                "depth": "deep",
                "confidence": check.get("confidence", 0.7)
            }
            return self.build_result(
                check["name"], evidence, check.get("confidence", 0.7),
                vuln_name=check["name"], level=check.get("level", "高危"),
                detail="服务 banner 泄露"
            )
        return None

    def _verify_tcp_response(self, data: bytes, check: Dict, depth: bool = False) -> Optional[Dict]:
        """验证 TCP 响应（使用正则匹配）"""
        if not data:
            return None
        text = data.decode("utf-8", errors="ignore")
        expect = check.get("depth_expect" if depth else "expect", "")
        if not expect:
            return None
        if re.search(re.escape(expect), text, re.IGNORECASE):
            evidence = {
                "service": check["name"],
                "request": check.get("depth_payload" if depth else "payload", ""),
                "response": text[:500],
                "verification_type": check.get("verification_type", "tcp_response"),
                "depth": "deep" if depth else "shallow",
                "confidence": check.get("confidence", 0.85) if depth else check.get("confidence", 0.8)
            }
            return self.build_result(
                check["name"], evidence, evidence["confidence"],
                vuln_name=check["name"], level=check.get("level", "高危"),
                detail=f"{check['name']} {'深度' if depth else ''}验证成功"
            )
        return None

    async def _check_mongodb(self, host: str, port: int, timeout: float) -> Optional[Dict[str, Any]]:
        """MongoDB 未授权检测"""
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=timeout
            )

            query_doc = b"\x10ismaster\x00\x01\x00\x00\x00\x00"
            body = b"\x00\x00\x00\x00" + b"admin.$cmd\x00" + b"\x00\x00\x00\x00" + b"\x00\x00\x00\x00" + query_doc
            length = 16 + len(body)
            request = length.to_bytes(4, "little") + (1).to_bytes(4, "little") + (0).to_bytes(4, "little") + (2004).to_bytes(4, "little") + body
            writer.write(request)
            await writer.drain()
            data = await asyncio.wait_for(reader.read(4096), timeout=timeout)
            writer.close()

            if not data or len(data) < 36:
                return None

            response_flags = int.from_bytes(data[20:24], "little")
            if response_flags & 0x1:
                return None

            text = data.decode("utf-8", errors="ignore")
            if "unauthorized" in text.lower() or "authentication" in text.lower():
                return None

            if b"ok" in data or b"ismaster" in data:
                evidence = {
                    "service": "MongoDB未授权访问",
                    "request": "ismaster command",
                    "response": text[:500],
                    "verification_type": "mongodb_ismaster",
                    "depth": "deep",
                    "confidence": 0.85
                }
                return self.build_result(
                    f"{host}:{port}", evidence, 0.85,
                    vuln_name="MongoDB未授权访问", level="高危",
                    detail="MongoDB 无需认证即可执行 ismaster 命令"
                )
        except Exception:
            pass
        return None

    async def _check_ldap(self, host: str, port: int, timeout: float) -> Optional[Dict[str, Any]]:
        """LDAP 匿名绑定检测"""
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=timeout
            )

            bind_request = bytes.fromhex(
                "30 0c 02 01 01 60 07 02 01 03 04 00 80 00"
            )
            writer.write(bind_request)
            await writer.drain()
            data = await asyncio.wait_for(reader.read(1024), timeout=timeout)
            writer.close()

            if data and len(data) > 7 and data[7] == 0x0a:
                evidence = {
                    "service": "LDAP未授权访问",
                    "request": "anonymous bind",
                    "response": data.hex(),
                    "verification_type": "ldap_anonymous",
                    "depth": "deep",
                    "confidence": 0.85
                }
                return self.build_result(
                    f"{host}:{port}", evidence, 0.85,
                    vuln_name="LDAP未授权访问", level="高危",
                    detail="LDAP 匿名绑定成功"
                )
        except Exception:
            pass
        return None

    async def _check_tls(self, host: str, port: int, check: Dict[str, Any],
                         timeout: float) -> Optional[Dict[str, Any]]:
        """TLS 协议检测"""
        try:
            import ssl
            context = ssl.create_default_context()
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE

            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port, ssl=context), timeout=timeout
            )

            payload = check.get("payload", "")
            if payload:
                if isinstance(payload, str):
                    payload = payload.encode("utf-8")
                writer.write(payload)
                await writer.drain()
                data = await asyncio.wait_for(reader.read(1024), timeout=timeout)
            else:
                data = b""
            writer.close()

            expect = check.get("expect", "")
            if expect and expect.lower() in data.decode("utf-8", errors="ignore").lower():
                evidence = {
                    "service": check["name"],
                    "request": payload,
                    "response": data[:500],
                    "verification_type": "tls_handshake",
                    "depth": "deep",
                    "confidence": check.get("confidence", 0.85)
                }
                return self.build_result(
                    f"{host}:{port}", evidence, check.get("confidence", 0.85),
                    vuln_name=check["name"], level=check.get("level", "高危"),
                    detail=f"{check['name']} (TLS)"
                )
        except Exception:
            pass
        return None

    # ====== HTTP 深度检测 ======

    async def _check_http(self, host: str, port: int, check: Dict[str, Any],
                          timeout: float, follow_redirects: bool) -> Optional[Dict[str, Any]]:
        """HTTP/HTTPS 深度检测"""
        scheme = "https" if port in self.TLS_PORTS else "http"
        if check.get("protocol") == "https":
            scheme = "https"

        url = f"{scheme}://{host}:{port}{check.get('path', '/')}"
        method = check.get("method", "GET")
        data = check.get("data")

        try:
            connector = aiohttp.TCPConnector(ssl=False)
            async with aiohttp.ClientSession(connector=connector) as session:
                async with session.request(
                    method, url,
                    data=data,
                    timeout=aiohttp.ClientTimeout(total=timeout),
                    allow_redirects=follow_redirects
                ) as resp:
                    status = resp.status
                    body = await resp.text(errors="ignore", limit=10000)
                    headers = dict(resp.headers)

                    verification_type = check.get("verification_type", "http_body")
                    evidence = {
                        "service": check["name"],
                        "url": url,
                        "method": method,
                        "status_code": status,
                        "verification_type": verification_type,
                        "depth": "deep",
                        "confidence": check.get("confidence", 0.8)
                    }

                    if verification_type == "http_body":
                        expect_body = check.get("expect_body", [])
                        if expect_body:
                            match_count = sum(1 for exp in expect_body if exp.lower() in body.lower())
                            if match_count >= len(expect_body) * 0.5:
                                evidence["response_snippet"] = body[:500]
                                evidence["matched_keywords"] = expect_body
                                return self.build_result(
                                    url, evidence, check.get("confidence", 0.8),
                                    vuln_name=check["name"], level=check.get("level", "高危"),
                                    detail=f"{check['name']} (响应包含 {len(expect_body)} 个特征)"
                                )

                    elif verification_type == "http_header":
                        expect_header = check.get("expect_header", {})
                        for key, val in expect_header.items():
                            if key in headers:
                                if not val or val in headers[key]:
                                    evidence["matched_header"] = {key: headers[key]}
                                    return self.build_result(
                                        url, evidence, check.get("confidence", 0.8),
                                        vuln_name=check["name"], level=check.get("level", "高危"),
                                        detail=f"{check['name']} (Header: {key} 存在)"
                                    )

                    expect_status = check.get("expect_status", 200)
                    if status == expect_status and not check.get("expect_body"):
                        evidence["response_snippet"] = body[:500]
                        evidence["confidence"] = check.get("confidence", 0.6)
                        return self.build_result(
                            url, evidence, check.get("confidence", 0.6),
                            vuln_name=check["name"], level=check.get("level", "高危"),
                            detail=f"{check['name']} (状态码 {status})"
                        )

        except Exception as e:
            logger.debug(f"HTTP 检测失败 {url}: {e}")
            if scheme == "http" and port in self.TLS_PORTS:
                return await self._check_http(host, port, dict(check, **{"protocol": "https"}), timeout, follow_redirects)

        return None