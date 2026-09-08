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

from plugins.os_finger_printer_plugin import OsFingerprintPlugin  # noqa: E402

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
    def setUp(self):
        self.plugin = OsFingerprintPlugin.__new__(OsFingerprintPlugin)

    def test_infer_initial_ttl(self):
        self.assertEqual(self.plugin._infer_initial_ttl(64), 64)
        self.assertEqual(self.plugin._infer_initial_ttl(40), 64)
        self.assertEqual(self.plugin._infer_initial_ttl(128), 128)
        self.assertEqual(self.plugin._infer_initial_ttl(100), 128)
        self.assertEqual(self.plugin._infer_initial_ttl(255), 255)
        self.assertEqual(self.plugin._infer_initial_ttl(250), 255)
        self.assertIsNone(self.plugin._infer_initial_ttl(None))

    def test_classify_windows_by_ttl_and_ports(self):
        guess, confidence, evidence = self.plugin._classify(
            [135, 139, 445, 3389], {"ttl": 128, "initial_ttl": 128, "window": 65535,
                                    "df": True, "tcp_options": [2, 1, 3, 1, 5], "hops": 0})
        self.assertEqual(guess, "Windows")
        self.assertGreaterEqual(confidence, 0.7)
        self.assertTrue(any("TTL=128" in e for e in evidence))
        self.assertTrue(any("3389" in e for e in evidence))

    def test_classify_linux_by_ttl_and_ports(self):
        guess, confidence, evidence = self.plugin._classify(
            [22, 80, 443], {"ttl": 64, "initial_ttl": 64, "window": 5840,
                            "df": True, "tcp_options": [2, 4, 8, 1, 3], "hops": 0})
        self.assertEqual(guess, "Linux/Unix")
        self.assertGreaterEqual(confidence, 0.7)
        self.assertTrue(any("TTL=64" in e for e in evidence))

    def test_classify_network_device_by_ttl(self):
        guess, confidence, evidence = self.plugin._classify(
            [23, 80], {"ttl": 255, "initial_ttl": 255, "window": 4128,
                       "df": False, "tcp_options": [2], "hops": 0})
        self.assertEqual(guess, "Network Device")
        self.assertGreaterEqual(confidence, 0.7)
        self.assertTrue(any("TTL=255" in e for e in evidence))

    def test_classify_fallback_ports_only(self):
        """无 TTL 信息时仍能基于端口给出判定且证据完整"""
        guess, confidence, evidence = self.plugin._classify([135, 445, 3389], {})
        self.assertEqual(guess, "Windows")
        self.assertTrue(any("开放端口" in e for e in evidence))

    def test_guess_os_backward_compatible(self):
        self.assertEqual(self.plugin._guess_os([3389, 445, 135]), "Windows")
        self.assertEqual(self.plugin._guess_os([22, 80, 443]), "Linux/Unix")
        self.assertEqual(self.plugin._guess_os([]), "Unknown")


if __name__ == "__main__":
    unittest.main(verbosity=2)
