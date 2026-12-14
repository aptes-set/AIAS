"""把 ``skills/<name>/`` 目录打成 skill zip（只读打包工具）。

存在的理由只有一个：**安装路径与测试路径必须共用同一份打包实现**。

* 手工 smoke：想验证「真装一遍行不行」时，用本脚本把仓库里的 skill 目录打成 zip，
  再 ``curl -X POST /skills/install --data-binary @dist/api-recon.zip`` 走一遍真实上传链路。
* fixture 复用：``ai-platform/tests/test_skill_packages.py`` 里需要一个「从真实目录造出来的包」，
  直接调 :func:`app.skillpkg.skill_zip.build_skill_zip` 就够了；但排查问题时用同一个 CLI
  手工复现同一份 zip，能避免「测试里能过、CLI 里装不上」这种只有测试 cover 的偏差。

三条边界（写在代码里，不靠自觉）：

1. **除 ``--out`` 目录外只读**：不碰 ``skills/`` 里的任何文件，也不改仓库里的其它路径。
2. **不写 git**：产物一律落在 ``--out``（默认 ``ai-platform/dist/skills``），该目录应被忽略。
3. **打包即校验**：每产出一个 zip 都立刻 ``parse_skill_zip`` 回读一次，确保「打出来的包装得回去」。
   校验失败直接非零退出，不留下半个产物。

用法::

    python ai-platform/scripts/export_skill_zips.py --out ai-platform/dist/skills
    python ai-platform/scripts/export_skill_zips.py --names api-recon --out /tmp/smoke

产出命名：``<name>.zip``，包内条目统一带 ``<name>/`` 前缀（与 ``build_skill_zip(root=name)`` 一致）。
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Sequence

#: 默认打这三个包（B17 新增）。顺序固定，便于 diff 产物列表。
DEFAULT_NAMES: tuple[str, ...] = ("api-recon", "playwright-cli", "scopesentry")

#: 打包时跳过的目录名：构建残留与版本库元数据，不属于 skill 内容。
SKIP_DIRS: frozenset[str] = frozenset({"__pycache__", ".git", ".idea", ".vscode", "node_modules"})

#: 打包时跳过的文件名（系统残留），与 ``skill_zip.is_junk_entry`` 的口径保持一致。
SKIP_FILES: frozenset[str] = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})

LOGGER = logging.getLogger("aias.export_skill_zips")

#: 本文件位于 ``ai-platform/scripts/``，上溯一层就是 ``ai-platform``。
_PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(_PLATFORM_ROOT) not in sys.path:  # pragma: no cover - 取决于调用方式
    sys.path.insert(0, str(_PLATFORM_ROOT))

from app.skillpkg.skill_zip import (  # noqa: E402  (路径注入之后才能 import)
    SKILL_MD,
    SkillPackageError,
    build_skill_zip,
    parse_skill_zip,
)


def default_skills_dir() -> Path:
    """仓库根的 ``skills/``：``ai-platform/scripts/x.py`` → 上溯三层。"""
    return Path(__file__).resolve().parents[2] / "skills"


def iter_skill_files(directory: Path) -> dict[str, bytes]:
    """读一个 skill 目录下的全部文本/二进制文件，返回 ``{相对路径: 字节}``。

    相对路径一律用 ``/`` 分隔（zip 条目语义），跳过 ``SKIP_DIRS`` / ``SKIP_FILES``
    与点开头的隐藏文件——它们要么是构建残留，要么是编辑器状态，打进包里只会让
    ``checksum`` 每次都不一致。
    """
    files: dict[str, bytes] = {}
    for path in sorted(directory.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(directory)
        if any(part in SKIP_DIRS or part.startswith(".") for part in relative.parts[:-1]):
            continue
        if relative.name in SKIP_FILES or relative.name.startswith("."):
            continue
        files[relative.as_posix()] = path.read_bytes()
    return files


def export_one(name: str, *, skills_dir: Path, out_dir: Path) -> Path:
    """打一个包并回读校验，返回产物路径。

    回读这一步不是形式主义：``build_skill_zip`` 会 ``skill_rel_path`` 校验每条路径，
    但「清单里的 ``entry`` 是否真的在包内」只有 ``parse_skill_zip`` 才校验。
    少了这一步，导出的包可能在安装时才发现问题。
    """
    skill_dir = skills_dir / name
    if not skill_dir.is_dir():
        raise SkillPackageError(f"skill 目录不存在：{skill_dir}")
    if not (skill_dir / SKILL_MD).is_file():
        raise SkillPackageError(f"skill 目录缺少 {SKILL_MD}：{skill_dir}")
    files = iter_skill_files(skill_dir)
    if SKILL_MD not in files:
        raise SkillPackageError(f"{SKILL_MD} 未被收进包内：{skill_dir}")
    payload = build_skill_zip(files, root=name)
    package = parse_skill_zip(payload, filename=f"{name}.zip")
    if package.name != name:
        raise SkillPackageError(
            f"包内 name {package.name!r} 与目录名 {name!r} 不一致"
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{name}.zip"
    tmp = out_dir / f".{name}.zip.tmp"
    tmp.write_bytes(payload)
    tmp.replace(target)
    LOGGER.info("导出 %s → %s（%d 个文件，%d 字节，entry=%s）",
                name, target, len(package.files), len(payload), package.manifest.entry)
    return target


def build_parser() -> argparse.ArgumentParser:
    """命令行参数。``--names`` 默认三包，``--out`` 必须显式给。"""
    parser = argparse.ArgumentParser(
        prog="export_skill_zips.py",
        description="把 skills/<name>/ 打成 skill zip（只读，产物只写 --out）",
    )
    parser.add_argument("--out", required=True, help="产物目录（默认建议 ai-platform/dist/skills）")
    parser.add_argument("--names", default=",".join(DEFAULT_NAMES),
                        help="要导出的包名，逗号分隔，默认 api-recon,playwright-cli,scopesentry")
    parser.add_argument("--skills-dir", default=str(default_skills_dir()),
                        help="skills 根目录，默认仓库根的 skills/")
    parser.add_argument("--log-level", default="INFO", help="日志级别")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """入口：逐个导出；任何一个失败即非零退出（不继续打后面的包）。"""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=str(args.log_level).upper(),
                        format="%(levelname)s %(name)s %(message)s")
    skills_dir = Path(args.skills_dir)
    out_dir = Path(args.out)
    names = [item.strip() for item in str(args.names).split(",") if item.strip()]
    if not names:
        LOGGER.error("--names 为空")
        return 2
    exported = 0
    for name in names:
        try:
            export_one(name, skills_dir=skills_dir, out_dir=out_dir)
        except (SkillPackageError, OSError) as exc:
            LOGGER.error("导出失败 %s：%s", name, exc)
            return 1
        exported += 1
    LOGGER.info("完成：%d 个包 → %s", exported, out_dir)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
