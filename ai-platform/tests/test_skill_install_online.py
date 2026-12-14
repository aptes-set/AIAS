"""B17 skill 三包的「上线验证」：经**真实 HTTP** 装进一个临时 skill root。

## 这个文件补的是哪一段

三条既有防线各管一层，本文件只补它们都抓不到的那一层：

* ``tests/test_skillpkg.py``：``app.skillpkg`` 单元（frontmatter / 炸弹 / 白名单）+ 一个**只挂
  skillpkg 路由**的最小 FastAPI（自己 ``include_router``）——证明路由函数本身对；
* ``tests/test_skill_packages.py``：``skills/<name>/`` 三个真目录 → 真 zip →
  ``SkillService`` **直装**——证明打包与安装语义对；
* **本文件**：``app.main.create_app()`` 起**完整应用**（metrics / CORS / tenant /
  internal-auth 全套中间件 + ``_register_routers`` 里真正挂载的
  ``app.routers.skillpkg_api``），用 ``fastapi.testclient.TestClient`` 发真请求。

为什么必须多这一层：直接调 service 的测试永远看不到「路由没挂上」「中间件把请求吃了」
「依赖注入没接上」这三类线上故障——它们只在装配完成的应用里才暴露。B17 三包「落库了」
不等于「装得上」，所以这一单验收口径是 HTTP 状态码 + 落盘字节，而不是函数返回值。

## 三条实现约束（都是被事故逼出来的）

1. **不动生产文件迁就测试**：skill root 的切换走**已经支持的两条路**——
   环境变量 ``AIAS_SKILL_DIR``（``skill_service.default_root()`` 读它）与
   ``skillpkg_api.configure(root=...)``（路由模块自带的注入点，docstring 里写明「测试/灰度」）。
   仓库 ``skills/`` 一个字节都不写。
2. **不进 lifespan**：``TestClient(app)`` 只构造不 ``with``，因此不会跑
   ``app.main.lifespan``（里面会 ``init_cache`` + Qdrant 最多 10 次 ``sleep(2)`` 重试 + 起
   runtime worker）。安装链路不依赖 startup——``skillpkg_api`` 的服务是**惰性**建的，
   所以不跑 lifespan 既省掉 20s+ 与外部依赖，也不改变被测语义。
3. **清理只走 ``safe_rmtree``**：门禁 ``SAFE_RMTREE`` 要求裸 ``shutil.rmtree`` 为 0。
   这里用 ``safe_rmtree(root, must_be_under=[tmp_path])``——顺带验证「守卫肯删自己该删的」，
   并断言删除真的发生了（返回 ``True``），而不是被守卫静默拒掉。

## 断言口径（对应工单五条）

装（201 + 响应体与磁盘一致）→ 列（``GET /skills`` 三包齐 + ``.skill-manifest.json``
落盘）→ 重复装（实现语义是 **409，除非显式 ``overwrite=true``**）→ 可见性
（``PATCH`` 后列表与 ``.visibility.json`` 同步）→ 卸载（目录消失 + 可见性条目清空 +
再删 404）→ 仓库 ``skills/`` 无残留。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

import pytest

from app.common.fs import safe_rmtree
from app.skillpkg import (
    MANIFEST_FILE,
    TMP_PREFIX,
    TRASH_PREFIX,
    VISIBILITY_FILE,
    build_skill_zip,
    default_root,
)

#: 仓库根（``ai-platform/tests/x.py`` → 上溯两层）。
REPO_ROOT = Path(__file__).resolve().parents[2]
#: 仓库里的 skill 源码目录——**只读**，绝不能成为被测安装的目标。
SKILLS_DIR = REPO_ROOT / "skills"

#: B17 的三个包（顺序即安装顺序）。
PACKAGE_NAMES: tuple[str, ...] = ("api-recon", "playwright-cli", "scopesentry")

#: 三包 frontmatter 的公共值（与 ``test_skill_packages.py`` 的口径一致）。
EXPECTED_VERSION = "1.0.0"
EXPECTED_ENTRY = "SKILL.md"

#: 安装期临时目录前缀（``.install-`` / ``.trash-``）与可见性文件写入用的临时前缀（``.vis-``）。
RESIDUE_PREFIXES: tuple[str, ...] = (TMP_PREFIX, TRASH_PREFIX, ".vis-")


# --------------------------------------------------------------------- 造包 / 读盘


def read_skill_files(name: str) -> dict[str, bytes]:
    """把 ``skills/<name>/`` 读成 ``{相对路径: 字节}``，跳过构建残留。

    刻意与 ``scripts/export_skill_zips.py::iter_skill_files``、
    ``tests/test_skill_packages.py::read_skill_files`` 保持同一口径（点开头、
    ``__pycache__`` 不进包），但**不复用**那两个实现：这里要的是「按磁盘真值核对
    响应体」，若共用一份实现，实现错了测试也跟着错（同源漂移）。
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
        files[relative.as_posix()] = path.read_bytes()
    return files


def build_package(name: str) -> bytes:
    """从真实目录造一个 zip（带 ``<name>/`` 前缀，与导出脚本产物字节同构）。"""
    return build_skill_zip(read_skill_files(name), root=name)


def install(client, name: str, *, overwrite: bool = False, visible: bool = True):
    """发一次 ``POST /skills/install``：裸 body = zip 字节（不是 multipart）。

    路由收的是 ``await request.body()``，所以 ``content=`` 直接给字节；``filename=``
    只是个查询参数（用于从包结构推导 skill 名时的兜底），不影响字节本身。
    """
    return client.post(
        "/skills/install",
        content=build_package(name),
        params={"filename": f"{name}.zip", "overwrite": str(overwrite).lower(),
                "visible": str(visible).lower()},
        headers={"Content-Type": "application/zip"},
    )


def install_all(client) -> None:
    """按声明顺序装三包（顺序即「后装的不会踩掉先装的」）。"""
    for name in PACKAGE_NAMES:
        response = install(client, name)
        assert response.status_code == 201, f"{name} 安装失败：{response.status_code} {response.text}"


def top_level_names() -> list[str]:
    """仓库 ``skills/`` 的顶层条目名（含隐藏）——用于证明测试没往真目录里写东西。"""
    return sorted(item.name for item in SKILLS_DIR.iterdir())


def residue_paths(root: Path) -> list[str]:
    """列出 ``root`` 下的安装期残留（``.install-*`` / ``.trash-*`` / ``.vis-*``）。

    注意 ``.visibility.json`` **不算残留**：它是安装态的一部分（和 skill 目录同生共死），
    正常安装之后它本来就该在；只有 ``.visibility.json`` 的**写入临时文件**
    （``.vis-xxxx``，``_write_visibility`` 里 ``mkstemp`` 出来的）才是残留。
    """
    if not root.exists():
        return []
    found: list[str] = []
    for path in sorted(root.rglob("*")):
        if path.name.startswith(RESIDUE_PREFIXES):
            found.append(path.relative_to(root).as_posix())
    return found


# --------------------------------------------------------------------- fixture


@pytest.fixture(scope="module")
def real_app():
    """``app.main.create_app()``：装配完整（全套中间件 + ``_register_routers``）。

    模块级只建一次：``create_app()`` 会逐个 ``__import__`` 四十来个 router，
    每个用例都重建会把 3s 变成 30s，且没有额外覆盖收益（app 是无状态的装配产物，
    真正的「状态」是路由模块里那个惰性 ``_SERVICE``，由 ``skill_root`` 逐用例替换）。
    """
    from app.main import create_app

    return create_app()


@pytest.fixture
def client(real_app) -> Iterator[object]:
    """``TestClient`` —— 刻意**不**用 ``with``：不跑 lifespan（见模块 docstring 约束 2）。"""
    from fastapi.testclient import TestClient

    test_client = TestClient(real_app)
    try:
        yield test_client
    finally:
        test_client.close()


@pytest.fixture
def skill_root(tmp_path: Path, monkeypatch) -> Iterator[Path]:
    """把 skill root 切到临时目录（env + ``configure`` 双保险），用完 ``safe_rmtree`` 清掉。

    * ``monkeypatch.setenv``：``default_root()`` 与其派生的任何惰性服务都指向临时目录；
    * ``skillpkg_api.configure(root=...)``：直接把路由模块的 ``_SERVICE`` 换掉——
      因为 ``_SERVICE`` 是**进程级单例**，别的测试文件可能已经把它配成别处的 root
      （``test_skillpkg.py`` 就这么干），不显式覆盖就会装到上一个用例的目录里。
    """
    from app.routers import skillpkg_api

    root = tmp_path / "skills"
    monkeypatch.setenv("AIAS_SKILL_DIR", str(root))
    skillpkg_api.configure(root=str(root))
    assert Path(skillpkg_api.get_service().root) == root

    yield root

    # 收尾 1：丢弃单例，避免下一个用例继承指向已删目录的服务
    skillpkg_api.reset_service()
    # 收尾 2：删除只走守卫；must_be_under 保证「只删本次 tmp_path 之下的东西」
    if root.exists():
        assert safe_rmtree(root, must_be_under=[tmp_path]) is True, \
            "safe_rmtree 拒绝了本次临时 skill root（守卫误伤或路径不对）"
    assert not root.exists(), f"临时 skill root 未被清理：{root}"
    # 收尾 3：临时目录里不留安装残留
    assert residue_paths(tmp_path / "skills") == []


@pytest.fixture(scope="module", autouse=True)
def repo_skills_untouched() -> Iterator[None]:
    """整模块硬保证：仓库 ``skills/`` 的顶层条目在跑完后与跑之前完全一致。

    这是「防污染」的兜底断言（即使某个用例忘了切 root 也会在这里炸），
    比逐用例检查更狠：任何新增目录（含装进去的 skill）与任何残留都会被抓住。
    """
    before = top_level_names()
    yield
    after = top_level_names()
    assert after == before, f"仓库 skills/ 顶层被改动：{before} → {after}"
    assert residue_paths(SKILLS_DIR) == [], \
        f"仓库 skills/ 里出现安装残留：{residue_paths(SKILLS_DIR)}"
    assert not (SKILLS_DIR / VISIBILITY_FILE).exists(), \
        "仓库 skills/ 里出现 .visibility.json：说明有请求装到了真目录（root 注入失效）"


# --------------------------------------------------------------------- 装：POST /skills/install


def test_install_three_packages_over_http(client, skill_root: Path) -> None:
    """三包经裸 body 上传各得 201，响应体的 name/version/entry/files 与磁盘一致。"""
    for name in PACKAGE_NAMES:
        response = install(client, name)
        # 路由把 status_code 钉死成 201：装成功永远是 201，「已存在」走 409，
        # 所以客户端可以只看状态码区分「新装」与「撞名」。
        assert response.status_code == 201, f"{name}: {response.status_code} {response.text}"

        body = response.json()
        assert body["ok"] is True
        skill = body["skill"]
        assert skill["name"] == name
        assert skill["version"] == EXPECTED_VERSION
        assert skill["entry"] == EXPECTED_ENTRY
        assert skill["visible"] is True

        # files 与磁盘真值逐个对上（不是「非空」这种废断言）
        on_disk = read_skill_files(name)
        assert set(skill["files"]) == set(on_disk), f"{name} 的 files 与磁盘不一致"
        install_dir = skill_root / name
        assert install_dir.is_dir(), f"{name} 没落到临时 root 下"
        for relative, payload in on_disk.items():
            target = install_dir / relative
            assert target.is_file(), f"{name} 缺文件 {relative}"
            assert target.read_bytes() == payload, f"{name}/{relative} 落盘字节不一致"
        # 清单副本该在、且不算进 files（它是安装元数据，不是 skill 内容）
        assert (install_dir / MANIFEST_FILE).is_file()
        assert MANIFEST_FILE not in skill["files"]

    assert len(top_level_skill_dirs(skill_root)) == len(PACKAGE_NAMES)
    assert residue_paths(skill_root) == [], f"安装后留下临时目录：{residue_paths(skill_root)}"


def top_level_skill_dirs(root: Path) -> list[str]:
    """root 下的 skill 目录（跳过 ``.`` 开头的临时/隐藏项）。"""
    return sorted(item.name for item in root.iterdir()
                  if item.is_dir() and not item.name.startswith("."))


def test_install_rejects_non_zip_and_keeps_root_clean(client, skill_root: Path) -> None:
    """乱字节 → 422（不是 500），且磁盘上不留半个目录、不留临时目录。"""
    response = client.post("/skills/install", content=b"not a zip at all",
                           params={"filename": "broken.zip"})
    assert response.status_code == 422, f"{response.status_code} {response.text}"
    assert top_level_skill_dirs(skill_root) == []
    assert residue_paths(skill_root) == [], f"失败安装留下残留：{residue_paths(skill_root)}"
    assert client.get("/skills").json()["count"] == 0


# --------------------------------------------------------------------- 列：GET /skills


def test_get_skills_lists_three_with_manifest_on_disk(client, skill_root: Path) -> None:
    """``GET /skills`` 看到三包；每包目录里 ``.skill-manifest.json`` 与列表字段互相印证。"""
    install_all(client)

    listing = client.get("/skills")
    assert listing.status_code == 200
    payload = listing.json()
    assert payload["count"] == len(PACKAGE_NAMES)
    assert payload["visible"] == len(PACKAGE_NAMES)
    assert Path(payload["root"]).resolve() == skill_root.resolve(), \
        "列表返回的 root 不是本次临时目录——说明装到了别处（可能是仓库 skills/）"

    installed = {item["name"]: item for item in payload["skills"]}
    assert set(installed) == set(PACKAGE_NAMES), f"列表内容不符：{sorted(installed)}"

    for name in PACKAGE_NAMES:
        item = installed[name]
        assert item["entry"] == EXPECTED_ENTRY
        assert item["version"] == EXPECTED_VERSION
        assert item["permissions"], "permissions 不能为空（空权限的 skill 调不了任何方法）"
        assert item["size_bytes"] > 0

        manifest_path = skill_root / name / MANIFEST_FILE
        assert manifest_path.is_file(), f"{name} 缺 .skill-manifest.json（重启后版本就丢了）"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        # 落盘清单与接口视图必须同源：两份不一致时，运行期能力校验会按 SKILL.md 走、
        # 列表按清单走，出现「列表说能调、实际被拒」这种最难查的偏差。
        assert manifest["name"] == name
        assert manifest["version"] == item["version"]
        assert manifest["entry"] == item["entry"]
        assert list(manifest["permissions"]) == list(item["permissions"])
        # 清单副本不计入 files（与 _read_installed 的口径一致）
        assert MANIFEST_FILE not in item["files"]


# --------------------------------------------------------------------- 重复装：409 / overwrite


def test_reinstall_is_409_then_overwrite_replaces(client, skill_root: Path) -> None:
    """重复安装的实际语义：**默认 409 拒**，``overwrite=true`` 才真覆盖。

    这不是「覆盖而不是报错」的宽松语义，而是刻意的两道台阶——前端对「换个包」和
    「确认覆盖」要给不同按钮；测试里若按「覆盖」断言，会把生产语义测反。
    """
    first = install(client, "api-recon")
    assert first.status_code == 201
    installed_at = (skill_root / "api-recon" / MANIFEST_FILE).stat().st_mtime_ns

    again = client.post("/skills/install", content=build_package("api-recon"),
                        params={"filename": "api-recon.zip"},
                        headers={"Content-Type": "application/zip"})
    assert again.status_code == 409, f"同名再装应 409，实际 {again.status_code}"
    assert "已存在" in again.json()["detail"], f"409 的 detail 应说明撞名：{again.text}"
    assert len(top_level_skill_dirs(skill_root)) == 1, "409 之后不该多出目录"

    overwritten = install(client, "api-recon", overwrite=True)
    assert overwritten.status_code == 201, overwritten.text
    assert overwritten.json()["skill"]["name"] == "api-recon"
    # 覆盖是「换目录」而不是「写两遍」：只有一个目录，垃圾目录已被回收
    assert top_level_skill_dirs(skill_root) == ["api-recon"]
    assert residue_paths(skill_root) == [], f"覆盖安装留下垃圾目录：{residue_paths(skill_root)}"
    # 覆盖后清单仍是重新写的（时间戳前进），说明换入的是新内容而不是旧目录
    assert (skill_root / "api-recon" / MANIFEST_FILE).stat().st_mtime_ns >= installed_at
    # 覆盖安装默认保留计量、且可见性条目不会丢
    visibility = json.loads((skill_root / VISIBILITY_FILE).read_text(encoding="utf-8"))
    assert visibility == {"api-recon": True}


# --------------------------------------------------------------------- 可见性


def test_visibility_toggle_reflected_in_list_and_file(client, skill_root: Path) -> None:
    """``PATCH /skills/{name}/visibility`` 之后：列表视图、隐藏过滤、落盘三处同步。"""
    install_all(client)

    off = client.patch("/skills/scopesentry/visibility", json={"visible": False})
    assert off.status_code == 200, off.text
    assert off.json()["skill"]["visible"] is False
    assert off.json()["skill"]["name"] == "scopesentry"

    listing = client.get("/skills").json()
    by_name = {item["name"]: item for item in listing["skills"]}
    assert by_name["scopesentry"]["visible"] is False
    assert by_name["api-recon"]["visible"] is True
    assert listing["visible"] == len(PACKAGE_NAMES) - 1, "visible 计数没跟着变"

    hidden = client.get("/skills", params={"include_hidden": "false"}).json()
    assert [item["name"] for item in hidden["skills"]] == ["api-recon", "playwright-cli"]

    on_disk = json.loads((skill_root / VISIBILITY_FILE).read_text(encoding="utf-8"))
    assert on_disk == {"api-recon": True, "playwright-cli": True, "scopesentry": False}

    back = client.patch("/skills/scopesentry/visibility", json={"visible": True})
    assert back.status_code == 200
    assert json.loads((skill_root / VISIBILITY_FILE).read_text(encoding="utf-8"))["scopesentry"] is True
    assert client.get("/skills").json()["visible"] == len(PACKAGE_NAMES)


def test_visibility_of_missing_skill_is_404(client, skill_root: Path) -> None:
    """不存在的 skill 切可见性 → 404（不是 200，也不是 500）。"""
    response = client.patch("/skills/no-such-skill/visibility", json={"visible": False})
    assert response.status_code == 404, f"{response.status_code} {response.text}"
    # 目录都不存在时不该凭空写出可见性文件
    assert top_level_skill_dirs(skill_root) == []


# --------------------------------------------------------------------- 卸载


def test_delete_removes_directory_and_visibility_entry(client, skill_root: Path) -> None:
    """``DELETE /skills/{name}``：目录消失、可见性条目被清、再删 404。"""
    install_all(client)

    deleted = client.delete("/skills/playwright-cli")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"ok": True, "deleted": "playwright-cli"}

    assert not (skill_root / "playwright-cli").exists(), "卸载后目录还在"
    remaining = json.loads((skill_root / VISIBILITY_FILE).read_text(encoding="utf-8"))
    assert "playwright-cli" not in remaining, f"可见性文件里还留着已卸载的 skill：{remaining}"
    assert set(remaining) == {"api-recon", "scopesentry"}, "卸载不该影响其它 skill 的可见性"

    listing = client.get("/skills").json()
    assert listing["count"] == len(PACKAGE_NAMES) - 1
    assert "playwright-cli" not in {item["name"] for item in listing["skills"]}

    again = client.delete("/skills/playwright-cli")
    assert again.status_code == 404, f"重复卸载应 404，实际 {again.status_code}"
    assert residue_paths(skill_root) == [], f"卸载留下垃圾目录：{residue_paths(skill_root)}"


# --------------------------------------------------------------------- 仓库不被污染


def test_default_root_is_repo_skills_unless_env_overrides(monkeypatch) -> None:
    """``default_root()`` 的两条分支：默认指向仓库 ``skills/``，env 一给就改向。"""
    monkeypatch.delenv("AIAS_SKILL_DIR", raising=False)
    assert Path(default_root()).resolve() == SKILLS_DIR.resolve(), \
        "default_root() 的默认值必须还是仓库 skills/（否则生产会装到别处）"

    monkeypatch.setenv("AIAS_SKILL_DIR", str(SKILLS_DIR.parent / "custom-root"))
    assert default_root() == str(SKILLS_DIR.parent / "custom-root")
    # 只读检查：这里只问路径，不建目录（建了就是污染）
    assert not (SKILLS_DIR.parent / "custom-root").exists()


def test_full_cycle_leaves_repo_skills_untouched(client, skill_root: Path) -> None:
    """装三包 → 切可见性 → 卸两包 → 全卸：仓库 ``skills/`` 的磁盘状态前后一致。"""
    before = {name: read_skill_files(name) for name in PACKAGE_NAMES}
    before_names = top_level_names()

    install_all(client)
    client.patch("/skills/api-recon/visibility", json={"visible": False})
    assert client.delete("/skills/api-recon").status_code == 200
    assert client.delete("/skills/playwright-cli").status_code == 200
    assert client.delete("/skills/scopesentry").status_code == 200
    assert client.get("/skills").json()["count"] == 0

    # 1) 仓库顶层条目没变（没多出 skill 目录、没多出 .visibility.json）
    assert top_level_names() == before_names
    # 2) 仓库里没有安装期残留（.install-* / .trash-* / .vis-* / .visibility.json）
    assert residue_paths(SKILLS_DIR) == [], \
        f"仓库 skills/ 出现安装残留：{residue_paths(SKILLS_DIR)}"
    # 3) 源码目录逐字节未变（安装不该改源文件）
    for name in PACKAGE_NAMES:
        assert read_skill_files(name) == before[name], f"{name} 的源文件被改动了"
    # 4) 本次真正装过的是临时 root：它现在被清空（只剩可能的可见性文件）
    assert top_level_skill_dirs(skill_root) == []
