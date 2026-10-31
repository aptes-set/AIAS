"""P5 云/容器域：S3/K8s/Registry/IaC 静态判定。"""
from __future__ import annotations

from app.agent.cloud_tools import analyze_k8s, analyze_registry, analyze_s3, scan_iac
from app.agent.executor import TOOL_NAMES


def test_s3_public_list_and_private():
    public = analyze_s3(200, "<ListBucketResult><Contents><Key>secret.txt</Key></Contents></ListBucketResult>")
    assert public["public_list"] is True
    assert {f["rule"] for f in public["findings"]} == {"s3.public_list", "s3.objects_exposed"}

    private = analyze_s3(403, "AccessDenied")
    assert private["public_list"] is False
    assert private["findings"][0]["rule"] == "s3.list_denied"


def test_k8s_anonymous_endpoints():
    out = analyze_k8s({"/version": 200, "/api/v1/namespaces": 200, "/api/v1/pods": 403})
    assert out["anonymous"] is True
    assert {f["rule"] for f in out["findings"]} == {"k8s.version_anonymous", "k8s.namespaces_anonymous"}


def test_registry_catalog_and_auth():
    assert analyze_registry(200)["anonymous"] is True
    authed = analyze_registry(401, {"WWW-Authenticate": "Basic"})
    assert authed["anonymous"] is False
    assert authed["findings"][0]["risk"] == "info"


def test_iac_scan_finds_public_patterns():
    text = """
    resource "aws_s3_bucket" "x" { acl = "public-read" }
    ingress { cidr_blocks = ["0.0.0.0/0"] }
    principal = "*"
    encrypted = false
    """
    out = scan_iac(text)
    rules = {f["rule"] for f in out["findings"]}
    assert {"iac.public_read_acl", "iac.open_ingress", "iac.wildcard_principal",
            "iac.unencrypted_volume"} <= rules
    assert out["count"] >= 4


def test_cloud_tools_registered():
    assert {"s3_bucket_check", "k8s_api_check", "registry_check", "iac_scan"} <= TOOL_NAMES
