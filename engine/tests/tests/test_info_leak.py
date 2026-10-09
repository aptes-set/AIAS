from core.vuln_engine.info_leak_engine import InfoLeakEngine
import json

def test_info_git_positive():
    assert InfoLeakEngine()._is_git_content("[core]\nrepositoryformatversion = 0") is True

def test_info_git_negative():
    assert InfoLeakEngine()._is_git_content("Welcome") is False

def test_info_svn_positive():
    e = InfoLeakEngine()
    assert e._is_svn_content("dir\nfile example") is True

def test_info_source_map_positive():
    e = InfoLeakEngine()
    assert e._is_source_map(json.dumps({"version": 3, "sources": ["a.js"], "mappings": "AAAA"})) is True

def test_info_source_map_negative():
    assert InfoLeakEngine()._is_source_map("plain javascript") is False
