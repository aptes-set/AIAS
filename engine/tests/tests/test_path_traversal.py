from core.vuln_engine.path_traversal_engine import PathTraversalEngine

def test_path_traversal_linux_signature():
    assert PathTraversalEngine()._contains_signature("root:x:0:0:root:/root:/bin/bash") == "linux"

def test_path_traversal_windows_signature():
    assert PathTraversalEngine()._contains_signature("[fonts]") == "windows"

def test_path_traversal_no_signature():
    assert PathTraversalEngine()._contains_signature("normal page") is None

def test_path_traversal_404_status():
    e = PathTraversalEngine()
    assert e._is_404("anything", 404) is True

def test_path_traversal_plausible_length():
    e = PathTraversalEngine()
    assert e._is_length_plausible("hello", "hello world") is True
