"""P1 统一脱敏：日志 / prompt / 事件同一实现。"""
from __future__ import annotations

import io
import logging

from app.agents.event_bus import CallbackEventBus
from app.security.redact import (
    RedactionFilter,
    redact_obj,
    redact_text,
)


def test_redact_text_patterns():
    assert '"password":"***"' in redact_text('{"password":"P@ssw0rd!"}')
    assert "password=***" in redact_text("password=P@ssw0rd!")
    assert "Bearer ***" in redact_text("Authorization: Bearer abc.def.ghi")
    assert "Cookie: ***" in redact_text("Cookie: sid=abc; token=xyz")


def test_redact_obj_nested_and_keys():
    out = redact_obj({
        "url": "https://app.test/x?token=abc",
        "auth": {"password": "P@ss", "user": "alice"},
        "items": [{"api_key": "AKIA123"}],
    })
    assert out["url"] == "https://app.test/x?token=***"
    assert out["auth"]["password"] == "***"
    assert out["auth"]["user"] == "alice"
    assert out["items"][0]["api_key"] == "***"


def test_event_bus_redacts():
    seen = []
    CallbackEventBus(seen.append).emit({
        "type": "tool_call",
        "args": {"url": "https://x/?token=abc", "password": "P@ss"},
    })
    assert seen[0]["args"]["password"] == "***"
    assert "token=***" in seen[0]["args"]["url"]


def test_logging_filter_masks_message():
    logger = logging.getLogger("sx.redact.test")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    logger.addFilter(RedactionFilter())
    logger.info('login password="P@ssw0rd!"')
    text = stream.getvalue()
    assert "P@ssw0rd!" not in text
    assert "***" in text
