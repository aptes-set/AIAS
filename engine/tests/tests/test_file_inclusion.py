from core.vuln_engine.file_include_engine import FileInclusionEngine
from unittest.mock import AsyncMock, patch
import asyncio

def test_lfi_signature_positive():
    e = FileInclusionEngine()
    assert e._contains_lfi_signature("root:x:0:0:root:/root:/bin/bash") is True

def test_lfi_signature_negative():
    e = FileInclusionEngine()
    assert e._contains_lfi_signature("normal application response") is False

def test_rfi_signature_positive():
    e = FileInclusionEngine()
    assert e._contains_rfi_signature("<?php phpinfo(); ?>") is True

def test_log_signature_positive():
    e = FileInclusionEngine()
    assert e._contains_log_signature("PHP Warning: include(/var/log/apache2/access.log)") is True

def test_file_include_plugin_delegates():
    async def run():
        with patch("plugins.file_inclusion_plugin.FileInclusionEngine") as cls:
            cls.return_value.scan = AsyncMock(return_value={"confidence": 0})
            result = await __import__("plugins.file_inclusion_plugin", fromlist=["FileInclusionPlugin"]).FileInclusionPlugin().run(
                "http://mock/?file=test"
            )
            assert result["confidence"] == 0
    asyncio.run(run())
