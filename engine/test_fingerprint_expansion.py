# -*- coding: utf-8 -*-
"""
服务指纹库扩充与 OS 指纹识别单元测试

运行: python -m unittest test_fingerprint_expansion.py -v
"""
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

FINGERPRINT_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "service_fingerprints.json"
)

# 真实模块/类名：plugins/os_fingerprint_plugin.py 里的 OSFingerprintPlugin
# （旧测试写的是 os_finger_printer_plugin / OsFingerprintPlugin，导入直接失败）
from plugins.os_fingerprint_plugin import OSFingerprintPlugin as OsFingerprintPlugin  # noqa: E402

# 每个类别的代表关键字：满足"每类别 >= 10 条"
CATEGORY_KEYWORDS = {
    "数据库": ["oracle", "sql server", "mongodb", "cassandra", "couchbase",
               "elasticsearch", "clickhouse", "tidb", "oceanbase", "postgresql",
               "mysql", "redis", "influxdb", "neo4j", "couchdb", "hive", "solr",
               "doris", "starrocks", "cockroach", "opensearch", "memcached"],
    "Web中间件": ["nginx", "apache", "tomcat", "iis", "weblogic", "websphere",
                  "jboss", "jetty", "resin", "tengine", "haproxy", "envoy",
                  "traefik", "kong", "apisix", "squid", "varnish", "litespeed"],
    "远程管理": ["rdp", "vnc", "telnet", "ssh", "ipmi", "ilo", "idrac",
                "winrm", "radmin", "teamviewer", "amt", "xrdp"],
    "物联网/工控": ["modbus", "bacnet", "mqtt", "coap", "dnp3", "s7comm",
                   "ethernet/ip", "fins", "melsec", "iec 60870", "niagara",
                   "codesys", "proconos"],
    "邮件服务": ["smtp", "pop3", "imap", "sendmail", "postfix", "exim",
                "exchange", "zimbra", "dovecot", "courier"],
    "文件服务": ["ftp", "smb", "nfs", "afp", "filing protocol", "webdav",
                "rsync", "tftp", "iscsi", "gluster", "minio", "ceph"],
    "缓存/消息": ["memcached", "rabbitmq", "activemq", "artemis", "kafka",
                 "redis", "zookeeper", "nats", "beanstalkd", "nsq", "pulsar",
                 "schema registry", "keydb", "dragonfly"],
    "容器与编排": ["docker", "kubernetes", "k3s", "kubelet", "etcd", "consul",
                  "nomad", "portainer", "containerd", "registry"],
    "监控与管理": ["prometheus", "grafana", "zabbix", "nagios", "nrpe", "snmp",
                 "jmx", "kibana", "netdata", "icinga", "checkmk", "cadvisor",
                 "victoriametrics", "graphite"],
    "其他": ["dns", "ntp", "ldap", "kerberos", "sip", "radius", "syslog",
            "whois", "openvpn", "socks", "rtsp", "xmpp", "stun", "wireguard"],
}


def load_services():
    with open(FINGERPRINT_FILE, "r", encoding="utf-8") as f:
        return json.load(f)["services"]


class TestFingerprintLibrary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.services = load_services()

    def test_total_count_at_least_500(self):
        self.assertGreaterEqual(len(self.services), 500,
                                f"指纹总数 {len(self.services)} 应 >= 500")

    def test_all_regexes_valid(self):
        for entry in self.services:
            for probe in entry.get("probes", []):
                for field in ("match", "extract"):
                    pattern = probe.get(field)
                    if pattern:
                        try:
                            re.compile(pattern)
                        except re.error as e:
                            self.fail(f"{entry['name']} 的 {field} 正则非法 {pattern!r}: {e}")

    def test_no_duplicate_service_port(self):
        seen = set()
        for entry in self.services:
            for port in entry["ports"]:
                key = (entry["name"], port)
                self.assertNotIn(key, seen, f"重复 (service, port): {key}")
                seen.add(key)

    def test_required_field_sane(self):
        for entry in self.services:
            required = entry.get("required", 1)
            self.assertIsInstance(required, int, f"{entry['name']} required 非整数")
            self.assertGreaterEqual(required, 1, f"{entry['name']} required < 1")
            self.assertLessEqual(required, len(entry["probes"]),
                                 f"{entry['name']} required 超过 probes 数")

    def test_entry_structure(self):
        for entry in self.services:
            self.assertIn("name", entry)
            self.assertIn("ports", entry)
            self.assertIn("required", entry)
            self.assertIn("probes", entry)
            self.assertTrue(entry["ports"])
            self.assertTrue(entry["probes"])

    def test_required_categories_coverage(self):
        """十类每类 >= 10 条"""
        for category, keywords in CATEGORY_KEYWORDS.items():
            count = sum(
                1 for entry in self.services
                if any(kw in entry["name"].lower() for kw in keywords)
            )
            self.assertGreaterEqual(count, 10,
                                    f"类别 [{category}] 仅 {count} 条，应 >= 10")


class TestOsFingerprintClassification(unittest.TestCase):
    """OS 判定契约（2026-12 现状：`_determine_os(ttl, ports)` 返回结构化 dict）。

    历史背景：本文件早先针对 `_classify/_guess_os/_infer_initial_ttl` 三个方法写断言，
    那套 API 已被 `_determine_os` 取代（大小写、返回结构、标签语言都变了），
    这里按当前实现对同一批行为（TTL、端口组合、无 TTL 兜底、Unknown）重新断言，
    不降低覆盖，只跟住契约。
    """

    def setUp(self):
        self.plugin = OsFingerprintPlugin.__new__(OsFingerprintPlugin)

    def test_ttl_rules_cover_canonical_values(self):
        """TTL 规则必须覆盖 64/128/255 三类典型初始值（等价于原 _infer_initial_ttl 的意图）。"""
        ranges = [(rule["min"], rule["max"]) for rule in self.plugin.TTL_RULES]
        for ttl in (64, 128, 255):
            self.assertTrue(
                any(lo <= ttl <= hi for lo, hi in ranges),
                f"TTL_RULES 未覆盖 {ttl}: {ranges}",
            )

    def test_classify_windows_by_ttl_and_ports(self):
        result = self.plugin._determine_os(128, [135, 139, 445, 3389])
        self.assertEqual(result["os_guess"], "Windows")
        self.assertGreaterEqual(result["confidence"], 0.7)
        self.assertTrue(any("TTL=128" in e for e in result["evidence"]), result["evidence"])
        self.assertTrue(any("3389" in e for e in result["evidence"]), result["evidence"])

    def test_classify_linux_by_ttl_and_ports(self):
        result = self.plugin._determine_os(64, [22, 80, 443])
        self.assertEqual(result["os_guess"], "Linux/Unix")
        self.assertGreaterEqual(result["confidence"], 0.7)
        self.assertTrue(any("TTL=64" in e for e in result["evidence"]), result["evidence"])

    def test_classify_network_device_by_ttl(self):
        result = self.plugin._determine_os(255, [23, 80])
        self.assertIn(result["os_guess"], ("网络设备", "Network Device"))
        self.assertGreaterEqual(result["confidence"], 0.7)
        self.assertTrue(any("TTL=255" in e for e in result["evidence"]), result["evidence"])

    def test_classify_fallback_ports_only(self):
        """没有 TTL 时仍能基于端口判定，并保留完整证据。"""
        result = self.plugin._determine_os(None, [135, 445, 3389])
        self.assertEqual(result["os_guess"], "Windows")
        self.assertTrue(any("开放端口" in e for e in result["evidence"]), result["evidence"])

    def test_unknown_without_any_signal(self):
        result = self.plugin._determine_os(None, [])
        self.assertEqual(result["os_guess"], "Unknown")
        self.assertEqual(result["confidence"], 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
