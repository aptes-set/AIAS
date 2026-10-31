"""P5：16 个域包结构/工具引用/自检。"""
from __future__ import annotations

from app.domains.packs import DOMAIN_PACKS, get_pack, validate


def test_sixteen_packs_and_validation_clean():
    assert len(DOMAIN_PACKS) == 16
    assert len({p.id for p in DOMAIN_PACKS}) == 16
    assert validate() == []


def test_each_pack_has_requirements_and_known_tools():
    from app.agent.executor import TOOL_NAMES

    for pack in DOMAIN_PACKS:
        assert len(pack.lab_requirements) >= 5, pack.id
        assert pack.tools, pack.id
        assert all(tool in TOOL_NAMES for tool in pack.tools), pack.id


def test_get_pack_and_unknown():
    assert get_pack("web").label == "Web 应用"
    assert get_pack("WEB").id == "web"
    assert get_pack("nope") is None


def test_pack_as_dict_is_serializable():
    data = get_pack("ctf").as_dict()
    assert data["lab_count"] >= 5
    assert "flag" in data["goals"]
    assert data["gaps"]
