from plugins.port_scan_plugin import PortScanPlugin

def test_port_parse_preset():
    p = PortScanPlugin()
    assert 80 in p._parse_ports("common")

def test_port_parse_ranges():
    assert PortScanPlugin()._parse_ports("80-82,443") == [80,81,82,443]

def test_port_parse_list_deduplicates():
    assert PortScanPlugin()._parse_ports([443, 80, 80]) == [80,443]

def test_port_guess_os_windows():
    p = PortScanPlugin()
    assert p._guess_os([{"port":135},{"port":139},{"port":445},{"port":3389}]) == "Windows"
