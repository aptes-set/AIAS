"""S8-06 skill 包验收测试：manifest / 方法白名单 / zip slip / 炸弹 / 安装态 / 计量。

重点钉住三类「装进去就出事」的输入，以及两类「装了但用不了」的状态：

* **zip slip**：``../``、绝对路径、驱动器号、``%2e%2e``——包解析阶段就必须拒；
* **压缩炸弹**：总额/单文件/条目数/压缩比，四个上限各一条用例（只测一个等于没测，
  因为炸弹作者只会挑没设上限的那个维度）；
* **方法白名单**：声明了 ``net:http`` 不代表能 ``run_command``；
* **装了但用不了**：缺 ``SKILL.md``、``entry`` 指向不存在的文件——这两条装成功
  的话，运行期才发现就晚了；
* **计量口径**：miss（要了不存在的 skill）不算 calls，否则「没人用」看起来有流量。

存储同样参数化 memory / SQLite（``usage_store`` fixture）。
"""

from __future__ import annotations

import io
import zipfile
from types import SimpleNamespace

import pytest

from app.skillpkg import (
    MethodNotAllowedError,
    SkillExistsError,
    SkillManifest,
    SkillNotFoundError,
    SkillPackage,
    SkillPackageError,
    SkillService,
    build_skill_zip,
    check_zip_methods,
    merge_stats,
    open_usage_store,
    parse_frontmatter,
    parse_skill_zip,
    skill_rel_path,
    valid_skill_name,
)
from app.skillpkg import skill_zip as sz
from app.skillpkg.skill_usage import SkillStat


SKILL_MD = """---
name: api-recon
version: 1.10
entry: SKILL.md
permissions: [net:http, fs:read]
description: API 侦察流程
license: MIT
---

# API 侦察

1. 抓 JS
2. 提接口
"""


def _zip(files: dict[str, str], *, root: str = "") -> bytes:
    return build_skill_zip(files, root=root)


# =========================================================== frontmatter / manifest


def test_parse_frontmatter_keeps_version_as_string():
    """``version: 1.10`` 不能被转成 float（会变成 1.1）。"""
    data = parse_frontmatter(SKILL_MD)
    assert data["name"] == "api-recon"
    assert data["version"] == "1.10"
    assert data["permissions"] == ["net:http", "fs:read"]


def test_manifest_from_frontmatter():
    manifest = SkillManifest.from_frontmatter(SKILL_MD)
    assert manifest.name == "api-recon"
    assert manifest.version == "1.10"
    assert manifest.entry == "SKILL.md"
    assert set(manifest.permissions) == {"net:http", "fs:read"}
    assert manifest.validate() is manifest


@pytest.mark.parametrize("name,ok", [
    ("api-recon", True),
    ("a", True),
    ("中文技能", True),
    ("API", False),          # 大写
    ("-a", False),           # 连字符开头
    ("a-", False),           # 连字符结尾
    ("a--b", False),         # 连续连字符
    ("a b", False),          # 空格
    ("a/b", False),          # 路径分隔符
    ("", False),
])
def test_valid_skill_name(name, ok):
    assert valid_skill_name(name) is ok


def test_manifest_rejects_unknown_permission():
    bad = SKILL_MD.replace("permissions: [net:http, fs:read]", "permissions: [root:all]")
    manifest = SkillManifest.from_frontmatter(bad)
    with pytest.raises(SkillPackageError):
        manifest.validate()


# =========================================================== 方法白名单


def test_method_whitelist_allows_only_declared():
    manifest = SkillManifest.from_frontmatter(SKILL_MD)
    from app.skillpkg import assert_method_allowed, method_allowed

    assert method_allowed(manifest, "http_get") is True
    assert method_allowed(manifest, "read_file") is True
    assert method_allowed(manifest, "run_command") is False
    assert_method_allowed(manifest, "http_post")          # 不抛
    with pytest.raises(MethodNotAllowedError):
        assert_method_allowed(manifest, "run_command")


def test_method_whitelist_empty_permissions_denies_all():
    md = "---\nname: doc-only\nversion: 0.1.0\n---\n\n# 纯文档 skill\n"
    manifest = SkillManifest.from_frontmatter(md)
    assert manifest.allowed_methods() == frozenset()
    with pytest.raises(MethodNotAllowedError):
        from app.skillpkg import assert_method_allowed

        assert_method_allowed(manifest, "read_file")


# =========================================================== 路径 / zip slip


@pytest.mark.parametrize("bad", [
    "../evil.md",
    "a/../../evil.md",
    "/etc/passwd",
    "C:/x.md",
    "a\\b.md",
    "a%2e%2e/b.md",
    "a//b.md",
    "x.",
])
def test_skill_rel_path_rejects(bad):
    with pytest.raises(SkillPackageError):
        skill_rel_path(bad)


def test_skill_rel_path_keeps_cjk():
    assert skill_rel_path("参考/清单.md") == "参考/清单.md"


def test_parse_rejects_zip_slip():
    """条目名带 ``..`` 的 zip 必须在解析阶段被拒（不是解到一半才发现）。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("SKILL.md", SKILL_MD)
        zf.writestr("../evil.md", "pwn")
    with pytest.raises(SkillPackageError):
        parse_skill_zip(buffer.getvalue(), filename="evil.zip")


def test_parse_rejects_missing_skill_md():
    with pytest.raises(SkillPackageError):
        parse_skill_zip(_zip({"a.md": "x"}), filename="no-md.zip")


def test_parse_skips_archiver_junk():
    payload = _zip({"SKILL.md": SKILL_MD, "ref/a.md": "x",
                    "__MACOSX/._SKILL.md": "junk", ".DS_Store": "junk"})
    package = parse_skill_zip(payload, filename="api-recon.zip")
    assert package.file_list() == ["SKILL.md", "ref/a.md"]


def test_parse_uses_shallowest_skill_md():
    payload = _zip({"SKILL.md": SKILL_MD, "nested/deep/SKILL.md": SKILL_MD})
    package = parse_skill_zip(payload, filename="api-recon.zip")
    assert package.root == ""
    assert package.name == "api-recon"


def test_parse_derives_name_from_root_dir():
    md = "---\nversion: 0.1.0\n---\n\n# 无名字\n"
    payload = _zip({"SKILL.md": md}, root="dir-name-skill")
    package = parse_skill_zip(payload, filename="whatever.zip")
    assert package.name == "dir-name-skill"


def test_parse_rejects_entry_not_in_package():
    md = SKILL_MD.replace("entry: SKILL.md", "entry: missing.md")
    with pytest.raises(SkillPackageError):
        parse_skill_zip(_zip({"SKILL.md": md}), filename="x.zip")


def test_parse_checksum_is_stable():
    payload = _zip({"SKILL.md": SKILL_MD, "ref/a.md": "x"}, root="api-recon")
    first = parse_skill_zip(payload, filename="a.zip")
    second = parse_skill_zip(payload, filename="a.zip")
    assert first.checksum == second.checksum
    assert isinstance(first, SkillPackage)


# =========================================================== 压缩炸弹 / 方法


def test_zip_too_large(monkeypatch):
    monkeypatch.setattr(sz, "MAX_ZIP_BYTES", 10)
    with pytest.raises(SkillPackageError):
        parse_skill_zip(_zip({"SKILL.md": SKILL_MD}), filename="big.zip")


def test_zip_too_many_entries(monkeypatch):
    monkeypatch.setattr(sz, "MAX_ENTRIES", 2)
    payload = _zip({"SKILL.md": SKILL_MD, "a.md": "a", "b.md": "b"})
    with pytest.raises(SkillPackageError):
        parse_skill_zip(payload, filename="many.zip")


def test_zip_single_file_too_large(monkeypatch):
    monkeypatch.setattr(sz, "MAX_FILE_BYTES", 32)
    with pytest.raises(SkillPackageError):
        parse_skill_zip(_zip({"SKILL.md": SKILL_MD}), filename="fat.zip")


def test_zip_compression_ratio_bomb(monkeypatch):
    """高压缩比的包在解压前就被拒（100MB 的 deflate 炸弹可以只占 100KB）。"""
    monkeypatch.setattr(sz, "MAX_COMPRESSION_RATIO", 2)
    payload = _zip({"SKILL.md": SKILL_MD, "big.txt": "a" * 5000})
    with pytest.raises(SkillPackageError):
        parse_skill_zip(payload, filename="bomb.zip")


def test_check_zip_methods_rejects_unsupported_and_encrypted():
    unsupported = SimpleNamespace(filename="a.bin", compress_type=99, flag_bits=0)
    with pytest.raises(SkillPackageError):
        check_zip_methods([unsupported])
    encrypted = SimpleNamespace(filename="b.md", compress_type=8, flag_bits=0x1)
    with pytest.raises(SkillPackageError):
        check_zip_methods([encrypted])


# =========================================================== 安装态


def _service(tmp_path) -> SkillService:
    return SkillService(tmp_path / "skills", usage_store=open_usage_store(None))


def test_service_install_list_get_uninstall(tmp_path):
    service = _service(tmp_path)
    payload = _zip({"SKILL.md": SKILL_MD, "ref/checklist.md": "- [ ] a"}, root="api-recon")
    info = service.install_zip(payload, filename="api-recon.zip")
    assert info.name == "api-recon"
    assert info.version == "1.10"
    assert info.visible is True
    assert sorted(info.files) == ["SKILL.md", "ref/checklist.md"]

    assert [item.name for item in service.list_skills()] == ["api-recon"]
    assert service.get("api-recon").name == "api-recon"
    assert service.manifest_of("api-recon").entry == "SKILL.md"

    assert service.uninstall("api-recon") is True
    assert service.list_skills() == []
    assert service.uninstall("api-recon") is False
    with pytest.raises(SkillNotFoundError):
        service.get("api-recon")


def test_service_install_requires_overwrite_flag(tmp_path):
    service = _service(tmp_path)
    payload = _zip({"SKILL.md": SKILL_MD}, root="api-recon")
    service.install_zip(payload, filename="a.zip")
    with pytest.raises(SkillExistsError):
        service.install_zip(payload, filename="a.zip")
    assert service.install_zip(payload, filename="a.zip", overwrite=True).name == "api-recon"


def test_service_visibility_roundtrip(tmp_path):
    service = _service(tmp_path)
    service.install_zip(_zip({"SKILL.md": SKILL_MD}, root="api-recon"), filename="a.zip")
    assert service.visible_skills() == ["api-recon"]
    assert service.set_visibility("api-recon", False).visible is False
    assert service.visible_skills() == []
    assert [item.name for item in service.list_skills(include_hidden=False)] == []
    # 可见性落盘：新实例（同一个 root）读到的是 False
    again = SkillService(tmp_path / "skills", usage_store=open_usage_store(None))
    assert again.get("api-recon").visible is False


def test_service_install_rejects_bad_package(tmp_path):
    service = _service(tmp_path)
    with pytest.raises(SkillPackageError):
        service.install_zip(b"not a zip", filename="bad.zip")
    assert service.list_skills() == []
    # 失败不留临时目录
    leftovers = [item.name for item in (tmp_path / "skills").iterdir()
                 if item.name.startswith(".install-")]
    assert leftovers == []


# =========================================================== 计量


@pytest.fixture(params=["memory", "sqlite"])
def usage_store(request, tmp_path):
    if request.param == "memory":
        return open_usage_store(None)
    return open_usage_store(str(tmp_path / "usage.db"))


def test_usage_aggregate(usage_store):
    usage_store.record("api-recon", duration_ms=10.0, at=100.0, task_id="t1",
                       agent_key="a")
    usage_store.record("api-recon", duration_ms=20.0, at=200.0, task_id="t2",
                       agent_key="a")
    usage_store.record("missing", duration_ms=0.0, at=150.0, found=False)
    stats = usage_store.stats()
    assert stats["api-recon"].calls == 2
    assert stats["api-recon"].total_ms == 30.0
    assert stats["api-recon"].avg_ms == 15.0
    assert stats["api-recon"].last_used_at == 200.0
    assert len(stats["api-recon"].tasks) == 2
    # miss 单独计，不算 calls
    assert stats["missing"].calls == 0
    assert stats["missing"].misses == 1
    summary = usage_store.summary()
    assert summary["total_calls"] == 2
    assert summary["missing"][0]["skill"] == "missing"


def test_merge_stats_keeps_never_used_skills():
    """装过但零调用的 skill 必须留在列表里（calls=0）。"""
    merged = merge_stats([SkillStat(skill="never-used")],
                         [SkillStat(skill="api-recon", calls=3, total_ms=9.0)])
    assert set(merged) == {"never-used", "api-recon"}
    assert merged["never-used"].calls == 0
    assert merged["never-used"].last_used_at is None
    assert merged["api-recon"].avg_ms == 3.0


def test_service_records_use_and_miss(tmp_path, usage_store):
    service = SkillService(tmp_path / "skills", usage_store=usage_store)
    service.install_zip(_zip({"SKILL.md": SKILL_MD}, root="api-recon"), filename="a.zip")
    service.record_use("api-recon", duration_ms=5.0, task_id="t1", agent_key="agent")
    service.record_use("never-installed", duration_ms=1.0, task_id="t1")
    summary = service.usage_summary()
    assert summary["installed"] == 1
    assert summary["total_calls"] == 1
    assert summary["missing"][0]["skill"] == "never-installed"
    assert len(service.recent_calls("api-recon")) == 1


def test_service_metered_context_records_even_on_error(tmp_path, usage_store):
    service = SkillService(tmp_path / "skills", usage_store=usage_store)
    service.install_zip(_zip({"SKILL.md": SKILL_MD}, root="api-recon"), filename="a.zip")
    with pytest.raises(RuntimeError):
        with service.metered("api-recon", task_id="t1"):
            raise RuntimeError("调用失败了")
    assert service.usage_summary()["total_calls"] == 1


# =========================================================== 路由（裸 body 安装）


def _client(tmp_path):
    """只挂 skillpkg 路由的 TestClient（不拉 app.main，避免整机初始化）。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.routers import skillpkg_api

    skillpkg_api.configure(service=SkillService(tmp_path / "skills",
                                                usage_store=open_usage_store(None)))
    app = FastAPI()
    app.include_router(skillpkg_api.router)
    return TestClient(app)


def test_router_install_accepts_raw_zip_body(tmp_path):
    """install 收裸 zip 字节：不依赖 python-multipart，挂载与安装都能跑通。"""
    client = _client(tmp_path)
    payload = _zip({"SKILL.md": SKILL_MD, "ref/a.md": "x"}, root="api-recon")
    resp = client.post("/skills/install", content=payload,
                       params={"filename": "api-recon.zip"})
    assert resp.status_code == 201
    assert resp.json()["skill"]["name"] == "api-recon"

    listed = client.get("/skills").json()
    assert [item["name"] for item in listed["skills"]] == ["api-recon"]

    # 同名再装：409（不是 422）
    again = client.post("/skills/install", content=payload,
                        params={"filename": "api-recon.zip"})
    assert again.status_code == 409

    visible = client.patch("/skills/api-recon/visibility", json={"visible": False})
    assert visible.json()["skill"]["visible"] is False

    usage = client.get("/skills/usage").json()["usage"]
    assert usage["installed"] == 1

    denied = client.post("/skills/check-method",
                         json={"skill": "api-recon", "method": "run_command"})
    assert denied.json()["allowed"] is False

    assert client.delete("/skills/api-recon").status_code == 200
    assert client.get("/skills").json()["count"] == 0


def test_router_install_rejects_garbage_body(tmp_path):
    """乱字节 → 422（包不合法），不是 500。"""
    client = _client(tmp_path)
    resp = client.post("/skills/install", content=b"not a zip")
    assert resp.status_code == 422
