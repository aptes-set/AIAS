from core.vuln_engine.command_engine import CommandExecutionEngine
from plugins.command_execution_plugin import CommandExecutionPlugin
from unittest.mock import AsyncMock, patch
import asyncio

def test_command_extract_delay():
    assert CommandExecutionEngine()._extract_delay("sleep 3") == 3.0

def test_command_default_delay():
    assert CommandExecutionEngine()._extract_delay("sleep") == 5.0

def test_command_zero_delay_uses_default():
    assert CommandExecutionEngine()._extract_delay("sleep 0") == 5.0

def test_command_extract_params():
    e = CommandExecutionEngine()
    assert e._extract_params("http://mock/?cmd=id&x=1") == {"cmd": "id", "x": "1"}

def test_command_raw_replacement():
    e = CommandExecutionEngine()
    assert "cmd=%3B" not in e._replace_param_raw("http://mock/?cmd=x", "cmd", ";id")

def test_command_plugin_delegates():
    async def run():
        with patch("plugins.command_execution_plugin.CommandExecutionEngine") as cls:
            cls.return_value.scan = AsyncMock(return_value={"confidence": 0, "evidence": None})
            result = await CommandExecutionPlugin().run("http://mock/?cmd=hello")
            assert result["confidence"] == 0
    asyncio.run(run())
