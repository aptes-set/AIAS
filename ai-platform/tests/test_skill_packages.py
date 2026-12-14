"""B17 skill 三包验收：真目录 → 真 zip → 真安装。

这里钉住的不是「文件存在」，而是**三条会真出事的链路**：

1. **打包 → 解析往返**：``skills/<name>/`` 里的文件打成 zip 后必须能被 ``parse_skill_zip``
   认出来（``name`` / ``entry`` / ``files`` 全对）。这条覆盖 ``build_skill_zip`` 与
   ``parse_skill_zip`` 的契约——两边任何一边改了路径语义，先在这里红。
2. **能力白名单**：三包的 ``permissions`` 非空且必须是 ``PERMISSION_METHODS`` 的子集。
   写一个 ``root:all`` 进去，运行期会被 ``assert_method_allowed`` 挡，但那时已经在跑任务了，
   所以要在安装期就判。
3. **安装态**：``SkillService`` 依次装三包 → ``list_skills()`` 三包齐、``.skill-manifest.json``
   落盘、``.visibility.json`` 可写、卸载后目录与可见性都干净。这四步对应
   「装上但用不了」的四类现场。

外加一组负向用例：缺 ``SKILL.md``、非法 ``name``、非法 ``permission``、``entry`` 不是 ``.md``、
路径 ``../evil``。判据统一是「抛 ``SkillPackageError`` 且磁盘不留目录」——只断言抛异常不够，
留下半个目录同样是事故。

**不提交二进制**：所有 zip 都是测试运行时从真实目录造出来的，用完即弃。
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import zipfile
from io import BytesIO
from pathlib import Path
from types import ModuleType
from typing import Mapping

import pytest

from app.skillpkg import (
    MANIFEST_FILE,
    PERMISSION_METHODS,
    VISIBILITY_FILE,
    SkillPackageError,
    SkillService,
    build_skill_zip,
    open_usage_store,
    parse_frontmatter,
    parse_skill_zip,
)

#: 仓库根（``ai-platform/tests/x.py`` → 上溯两层）。
REPO_ROOT = Path(__file__).resolve().parents[2]
#: skill 源码目录。
SKILLS_DIR = REPO_ROOT / "skills"

#: B17 的三个包。
PACKAGE_NAMES: tuple[str, ...] = ("api-recon", "playwright-cli", "scopesentry")

#: SKILL.md 行数下限（api-recon 400 / playwright-cli 420 / scopesentry 330，取共同下界）。
MIN_SKILL_LINES = 300

#: 三组必备 H2 关键词（与 ``scripts/acceptance_gate.py`` 的 S5-03 口径一致）。
REQUIRED_SECTIONS: tuple[str, ...] = ("失败模式", "判据", "工具选择")

#: scopesentry frontmatter 的键集（闭合 YAML 的七键）。
SCOPESENTRY_KEYS: frozenset[str] = frozenset({
    "name", "version", "entry", "permissions", "mcps", "description", "license",
})

#: 打包时不该进包的残留（写死一份，防止实现与测试同源漂移）。
JUNK_NAMES: frozenset[str] = frozenset({".DS_Store", "Thumbs.db", "desktop.ini", "__pycache__"})

#: 容量上限：一个 skill 包不该超过 5MB（防「塞样本进 skill」这种事故）。
MAX_PACKAGE_BYTES = 5 << 20

#: 真实域名判据：``scheme://host.tld`` 形式。用它而不是裸 ``.com``——后者会命中 ``re.compile``。
REAL_HOST_PATTERN = re.compile(r"https?://[A-Za-z0-9][A-Za-z0-9.-]*\.(?:com|cn|net|org|io|dev)\b")

#: 脚本入参必须用的大写占位符（与 ``templates/config.template.json`` 的键一致）。
#: ``TARGET`` 不进这一组：脚本只接 ``BASE_URL``，主机名由配置模板里那一条派生。
SCRIPT_PLACEHOLDERS: tuple[str, ...] = ("BASE_URL", "OUTDIR", "BUNDLE_DIR", "COOKIE")


def read_skill_files(name: str) -> dict[str, bytes]:
    """把 ``skills/<name>/`` 读成 ``{相对路径: 字节}``，跳过构建残留。

    与 ``ai-platform/scripts/export_skill_zips.py`` 的口径一致：点开头的文件、
    ``__pycache__``、系统残留都不进包——否则 ``checksum`` 每台机器都不同。
    """
    root = SKILLS_DIR / name
    assert root.is_dir(), f"skill 目录不存在：{root}"
    files: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
            continue
        if relative.name in JUNK_NAMES:
            continue
        files[relative.as_posix()] = path.read_bytes()
    return files


def build_package(name: str) -> bytes:
    """从真实目录造一个 zip（带 ``<name>/`` 前缀，与导出的产物一致）。"""
    return build_skill_zip(read_skill_files(name), root=name)


def skill_text(name: str, relative: str = "SKILL.md") -> str:
    """读一个 skill 内的文本文件（默认 SKILL.md），按 UTF-8 解码。"""
    path = SKILLS_DIR / name / relative
    return path.read_text(encoding="utf-8")


def frontmatter_block(text: str) -> tuple[list[str], list[str]]:
    """拆出 ``(frontmatter 内容行, 全文行)``，用于检查闭合与行数。"""
    lines = text.splitlines()
    assert lines and lines[0].strip() == "---", "SKILL.md 第一行必须是 ---"
    closers = [index for index, line in enumerate(lines) if line.strip() == "---"]
    assert len(closers) == 2, f"frontmatter 必须只有一对 ---（实际 {len(closers)} 处）"
    return lines[1:closers[1]], lines


def _service(tmp_path: Path) -> SkillService:
    """建一个隔离的 SkillService（内存计量，不落 sqlite 文件）。"""
    return SkillService(tmp_path / "skills", usage_store=open_usage_store(None))


def _install_all(service: SkillService) -> None:
    """依次安装三包（顺序即声明顺序，用于钉「后装的不会踩掉先装的」）。"""
    for name in PACKAGE_NAMES:
        service.install_zip(build_package(name), filename=f"{name}.zip")


# =========================================================== 往返：打包 → 解析


@pytest.mark.parametrize("name", PACKAGE_NAMES)
def test_package_parses_roundtrip(name: str) -> None:
    """三包都能从真实目录打包再解析，且 name/entry/files 对得上磁盘。"""
    payload = build_package(name)
    assert len(payload) < MAX_PACKAGE_BYTES, "包体超出 5MB，检查是否误把样本塞进 skill"

    package = parse_skill_zip(payload, filename=f"{name}.zip")
    assert package.name == name
    assert package.manifest.entry == "SKILL.md"
    assert package.root == name, "导出包必须带 <name>/ 前缀"
    assert "SKILL.md" in package.files

    on_disk = read_skill_files(name)
    assert set(package.files) == set(on_disk), "包内文件集合与磁盘不一致（打包漏文件或多了残留）"
    assert package.total_bytes == sum(len(data) for data in on_disk.values())
    assert package.checksum == parse_skill_zip(payload, filename=f"{name}.zip").checksum


@pytest.mark.parametrize("name", PACKAGE_NAMES)
def test_package_permissions_declared_and_known(name: str) -> None:
    """permissions 非空，且每一项都在 ``PERMISSION_METHODS`` 里。"""
    manifest = parse_skill_zip(build_package(name), filename=f"{name}.zip").manifest
    assert manifest.permissions, "permissions 不能为空（空权限的 skill 调用任何方法都会被挡）"
    unknown = [item for item in manifest.permissions if item not in PERMISSION_METHODS]
    assert unknown == [], f"出现未知能力 {unknown}，只允许 {sorted(PERMISSION_METHODS)}"
    assert manifest.allowed_methods(), "声明的权限应至少解锁一个方法"
    assert manifest.license == "Apache-2.0"
    assert manifest.version == "1.0.0"
    assert manifest.description, "description 是下游选 skill 的唯一依据"


# =========================================================== 正文结构


@pytest.mark.parametrize("name", PACKAGE_NAMES)
def test_skill_md_has_required_sections_and_length(name: str) -> None:
    """三份 SKILL.md 都 ≥300 行，且含「失败模式 / 判据 / 工具选择」三组关键词。"""
    text = skill_text(name)
    lines = text.splitlines()
    assert len(lines) >= MIN_SKILL_LINES, f"{name}/SKILL.md 只有 {len(lines)} 行"
    gaps = [section for section in REQUIRED_SECTIONS if section not in text]
    assert gaps == [], f"{name}/SKILL.md 缺必备章节 {gaps}"
    # 三组关键词必须出现在 H2 上，不能只是正文里提了一嘴
    h2 = [line.strip() for line in lines if line.startswith("## ")]
    for section in REQUIRED_SECTIONS:
        assert any(section in heading for heading in h2), f"{name}/SKILL.md 的 H2 里没有「{section}」"


def test_scopesentry_frontmatter_is_closed_yaml() -> None:
    """scopesentry 的 frontmatter：闭合、键集正确、description 是 str。"""
    text = skill_text("scopesentry")
    front, lines = frontmatter_block(text)
    assert len(front) <= 8, f"frontmatter 超过 8 行（实际 {len(front)} 行）"
    data = parse_frontmatter(text)
    assert set(data) == set(SCOPESENTRY_KEYS), f"键集不符：{sorted(data)}"
    assert data["name"] == "scopesentry"
    assert data["entry"] == "SKILL.md"
    assert data["permissions"] == ["net:http", "fs:read"]
    assert data["mcps"] == ["scopesentry"]
    assert isinstance(data["description"], str) and data["description"]
    assert data["license"] == "Apache-2.0"
    # 全文只允许 <主机> / ssk_<占位> 这类占位，不出现真实 Key 与真实域名
    assert "ssk_<占位>" in text
    assert not REAL_HOST_PATTERN.search(text), "正文里出现真实域名（应统一写成 <主机>）"
    assert not re.search(r"ssk_[A-Za-z0-9]{8,}", text), "正文里出现疑似真实 API Key"


def test_api_recon_ships_reference_and_scripts() -> None:
    """api-recon 必须带 ``reference.md`` 与 ≥6 个脚本，且脚本语法可编译。"""
    root = SKILLS_DIR / "api-recon"
    assert (root / "reference.md").is_file(), "缺 reference.md（grep 配方与排障手册）"
    reference = (root / "reference.md").read_text(encoding="utf-8")
    assert len(reference.splitlines()) >= 400, "reference.md 应 ≥400 行的配方与排障"

    scripts = sorted((root / "scripts").glob("*"))
    py_scripts = [path for path in scripts if path.suffix == ".py"]
    js_scripts = [path for path in scripts if path.suffix == ".js"]
    assert len(py_scripts) >= 4, f"Python 脚本不足：{[p.name for p in py_scripts]}"
    assert len(js_scripts) >= 2, f"JS 脚本不足：{[p.name for p in js_scripts]}"
    assert len(py_scripts) + len(js_scripts) >= 6
    assert (root / "scripts" / "package.json").is_file()
    assert (root / "templates" / "config.template.json").is_file()

    # 脚本正文里的占位符：不许写死真实域名（``.com`` 会误命中 ``re.compile``，故用域名正则）
    bodies: dict[str, str] = {}
    for path in py_scripts + js_scripts:
        body = path.read_text(encoding="utf-8")
        bodies[path.name] = body
        assert not REAL_HOST_PATTERN.search(body), f"{path.name} 里出现真实域名"
    # preload.js 是被注入页面的钩子，没有 CLI 入参，只核它的自我约束声明
    preload = bodies.get("preload.js", "")
    assert "document_start" in preload, "preload.js 必须声明在 document_start 注入"
    assert "__APIAS_CALLS__" in preload, "preload.js 必须把调用记录挂到 __APIAS_CALLS__"
    for name, body in bodies.items():
        if name == "preload.js":
            continue
        assert any(token in body for token in SCRIPT_PLACEHOLDERS), \
            f"{name} 里没有占位符，可能写死了具体目标"
    joined = "\n".join(bodies.values())
    missing = [token for token in SCRIPT_PLACEHOLDERS if token not in joined]
    assert missing == [], f"脚本集合里缺这些占位符：{missing}"
    template = (root / "templates" / "config.template.json").read_text(encoding="utf-8")
    assert "TARGET" in template and "BASE_URL" in template and "COOKIE" in template


def test_playwright_cli_ships_nine_references() -> None:
    """playwright-cli 的 ``references/`` ≥9 篇，逐篇 ≥40 行，test-generation ≥300 行。"""
    root = SKILLS_DIR / "playwright-cli" / "references"
    assert root.is_dir(), "缺 references/ 目录"
    files = sorted(path for path in root.glob("*.md") if path.is_file())
    assert len(files) >= 9, f"references 不足 9 篇：{[p.name for p in files]}"
    thin = [path.name for path in files if len(path.read_text(encoding="utf-8").splitlines()) < 40]
    assert thin == [], f"以下 reference 少于 40 行：{thin}"
    generation = root / "test-generation.md"
    assert generation.is_file(), "缺 test-generation.md"
    assert len(generation.read_text(encoding="utf-8").splitlines()) >= 300


# =========================================================== 安装态


def test_service_installs_three_packages_in_order(tmp_path: Path) -> None:
    """依次装三包后：list 齐、清单落盘、files 与磁盘一致。"""
    service = _service(tmp_path)
    _install_all(service)

    installed = {info.name: info for info in service.list_skills()}
    assert set(installed) == set(PACKAGE_NAMES), f"安装结果不符：{sorted(installed)}"
    for name in PACKAGE_NAMES:
        info = installed[name]
        assert info.version == "1.0.0"
        assert info.entry == "SKILL.md"
        assert info.visible is True
        assert set(info.files) == set(read_skill_files(name))
        manifest_path = service.root / name / MANIFEST_FILE
        assert manifest_path.is_file(), f"{name} 缺 .skill-manifest.json"
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert payload["name"] == name
        assert payload["entry"] == "SKILL.md"
        assert payload["permissions"], "清单副本里 permissions 不能为空"
    # 三包都在同一个 root 下，互不覆盖
    assert len({info.name for info in service.list_skills()}) == len(PACKAGE_NAMES)


def test_visibility_file_is_writable(tmp_path: Path) -> None:
    """``skills/.visibility.json`` 可写、可跨实例读回。"""
    service = _service(tmp_path)
    _install_all(service)
    path = service.root / VISIBILITY_FILE
    assert path.is_file(), "安装后应落下可见性文件"
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert set(on_disk) == set(PACKAGE_NAMES)

    service.set_visibility("scopesentry", False)
    after = json.loads(path.read_text(encoding="utf-8"))
    assert after["scopesentry"] is False
    assert service.visible_skills() == ["api-recon", "playwright-cli"]

    # 新实例（同一 root）读到的是落盘值
    again = SkillService(service.root, usage_store=open_usage_store(None))
    assert again.get("scopesentry").visible is False


def test_uninstall_cleans_directories_and_visibility(tmp_path: Path) -> None:
    """卸载后目录、可见性条目都清理干净，且不留临时/垃圾目录。"""
    service = _service(tmp_path)
    _install_all(service)
    for name in PACKAGE_NAMES:
        assert service.uninstall(name) is True
        assert not (service.root / name).exists()

    assert service.list_skills() == []
    remaining = json.loads((service.root / VISIBILITY_FILE).read_text(encoding="utf-8"))
    assert remaining == {}, f"可见性文件里还留着已卸载的 skill：{remaining}"
    leftovers = [item.name for item in service.root.iterdir()
                 if item.name.startswith((".install-", ".trash-", ".vis-"))]
    assert leftovers == [], f"卸载后留下临时目录：{leftovers}"
    assert service.uninstall("api-recon") is False, "重复卸载应返回 False 而不是抛异常"


# =========================================================== 负向：包不合法

#: 五类必须被挡在解析阶段的坏包。
BAD_PACKAGE_CASES: tuple[tuple[str, dict[str, str | bytes]], ...] = (
    ("missing-skill-md", {"a.md": "x"}),
    ("illegal-name", {
        "SKILL.md": "---\nname: API\nversion: 1.0.0\nentry: SKILL.md\n"
                    "permissions: [fs:read]\n---\n\n# x\n",
    }),
    ("illegal-permission", {
        "SKILL.md": "---\nname: bad-perm\nversion: 1.0.0\nentry: SKILL.md\n"
                    "permissions: [root:all]\n---\n\n# x\n",
    }),
    ("entry-not-markdown", {
        "SKILL.md": "---\nname: bad-entry\nversion: 1.0.0\nentry: scripts/run.sh\n"
                    "permissions: [exec]\n---\n\n# x\n",
        "scripts/run.sh": "#!/bin/sh\n",
    }),
)


def _raw_zip(entries: Mapping[str, str | bytes]) -> bytes:
    """手工造 zip（故意绕过 ``build_skill_zip`` 的路径校验，用于测解析侧）。"""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as handle:
        for name, data in entries.items():
            payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
            handle.writestr(name, payload)
    return buffer.getvalue()


@pytest.mark.parametrize("case,entries", BAD_PACKAGE_CASES, ids=[c[0] for c in BAD_PACKAGE_CASES])
def test_parse_rejects_bad_packages(case: str, entries: Mapping[str, str | bytes]) -> None:
    """四类坏包在 ``parse_skill_zip`` 阶段就被挡（不进入安装）。"""
    with pytest.raises(SkillPackageError):
        parse_skill_zip(_raw_zip(entries), filename=f"{case}.zip")


def test_parse_rejects_parent_traversal_entry() -> None:
    """条目名带 ``../`` 的包必须在解析阶段拒（zip slip）。"""
    good = "---\nname: evil\nversion: 1.0.0\nentry: SKILL.md\npermissions: [fs:read]\n---\n\n# x\n"
    payload = _raw_zip({"SKILL.md": good, "../evil.md": "pwn"})
    with pytest.raises(SkillPackageError):
        parse_skill_zip(payload, filename="evil.zip")


@pytest.mark.parametrize("case,entries", BAD_PACKAGE_CASES, ids=[c[0] for c in BAD_PACKAGE_CASES])
def test_install_of_bad_package_leaves_no_directory(
    tmp_path: Path, case: str, entries: Mapping[str, str | bytes]
) -> None:
    """坏包安装失败后，磁盘上不留 skill 目录、不留临时目录。"""
    service = _service(tmp_path)
    with pytest.raises(SkillPackageError):
        service.install_zip(_raw_zip(entries), filename=f"{case}.zip")
    assert service.list_skills() == []
    children = [item.name for item in service.root.iterdir()]
    assert children == [], f"安装失败却留下了 {children}"
    assert not (service.root / ".visibility.json").exists()


def test_install_rejects_duplicate_without_overwrite(tmp_path: Path) -> None:
    """同名再装要显式 overwrite：默认拒，显式给才换版本。"""
    from app.skillpkg import SkillExistsError

    service = _service(tmp_path)
    payload = build_package("api-recon")
    service.install_zip(payload, filename="api-recon.zip")
    with pytest.raises(SkillExistsError):
        service.install_zip(payload, filename="api-recon.zip")
    info = service.install_zip(payload, filename="api-recon.zip", overwrite=True)
    assert info.name == "api-recon"
    assert [item.name for item in service.list_skills()] == ["api-recon"]


# =========================================================== 导出工具


def load_export_module() -> ModuleType:
    """按文件路径加载 ``ai-platform/scripts/export_skill_zips.py``（scripts 不是包）。"""
    path = REPO_ROOT / "ai-platform" / "scripts" / "export_skill_zips.py"
    spec = importlib.util.spec_from_file_location("aias_export_skill_zips", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_export_script_produces_installable_zips(tmp_path: Path) -> None:
    """导出脚本产出的 zip 能被解析，且文件集合与磁盘一致（手工 smoke 的同一条链路）。"""
    module = load_export_module()
    outdir = tmp_path / "dist"
    code = module.main(["--out", str(outdir), "--names", ",".join(PACKAGE_NAMES),
                        "--skills-dir", str(SKILLS_DIR), "--log-level", "WARNING"])
    assert code == 0
    for name in PACKAGE_NAMES:
        target = outdir / f"{name}.zip"
        assert target.is_file(), f"未导出 {name}.zip"
        package = parse_skill_zip(target.read_bytes(), filename=target.name)
        assert package.name == name
        assert set(package.files) == set(read_skill_files(name))


def test_export_script_skips_junk_and_reports_missing(tmp_path: Path) -> None:
    """导出脚本跳过构建残留，并对不存在的包名非零退出。"""
    module = load_export_module()
    code = module.main(["--out", str(tmp_path / "dist"), "--names", "no-such-skill",
                        "--skills-dir", str(SKILLS_DIR), "--log-level", "CRITICAL"])
    assert code == 1
    files: dict[str, bytes] = module.iter_skill_files(SKILLS_DIR / "api-recon")
    junk = [rel for rel in files if rel.startswith(".") or "__pycache__" in rel]
    assert junk == [], f"残留文件被收进包：{junk}"
    assert "SKILL.md" in files and "scripts/harvest_static.py" in files
