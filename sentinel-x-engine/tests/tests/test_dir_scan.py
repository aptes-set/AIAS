from plugins.dir_scan_plugin import DirScanPlugin
from pathlib import Path
import tempfile

def test_dir_default_dict_contains_admin():
    assert "admin" in DirScanPlugin.DEFAULT_DICT

def test_dir_load_missing_uses_default():
    p = DirScanPlugin()
    assert p._load_dict("Z:\\definitely-missing-dir-dict.txt") == p.DEFAULT_DICT

def test_dir_load_custom_file():
    p = DirScanPlugin()
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "dict.txt"
        f.write_text("# comment\nadmin\nlogin\n\n", encoding="utf-8")
        assert p._load_dict(str(f)) == ["admin", "login"]

def test_dir_load_templates():
    p = DirScanPlugin()
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "templates.json"
        f.write_text('{"api":["/v1","/v2"],"bad":"ignore"}', encoding="utf-8")
        assert p._load_templates(str(f)) == {"api": ["/v1","/v2"]}
