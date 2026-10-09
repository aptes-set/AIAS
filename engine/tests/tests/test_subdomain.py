from plugins.subdomain_scan_plugin import SubdomainScanPlugin

def test_subdomain_plugin_metadata():
    assert SubdomainScanPlugin.plugin_name == "subdomain_scan"

def test_subdomain_plugin_type():
    assert SubdomainScanPlugin.plugin_type == "domain"

def test_subdomain_plugin_version():
    assert SubdomainScanPlugin.plugin_version

def test_subdomain_plugin_description():
    assert "子域名" in SubdomainScanPlugin.plugin_description
