"""静态端点候选抽取：从下载好的 bundle / sourcemap / HTML 里抽接口候选。

为什么单独一个脚本而不是几条 ``grep``：``grep`` 的输出是给眼睛看的，脚本的输出是给
``build_perm_tree.py`` 与下游 ``input`` 消费的。两者的差别在**口径固定**——同一条正则在
任何机器上跑出的行数、字段名、``confidence`` 都一致，报告才能跨轮次比对 ``checksum``。

本脚本只做三件确定性的事，刻意不做判定：

1. **抽**：按 ``PATH_PATTERNS`` 抽路径候选（引号内、模板字符串内、对象键值内）。
2. **筛**：按前缀白名单/黑名单过滤，丢掉 ``/static``、``/assets`` 这类静态资源噪声。
3. **记**：写 JSONL，带 ``file`` / ``line`` / ``src``，并统一打 ``confidence=hint``。

它**不判定可达性、不猜 method、不合并归一**。可达性属于运行时层（``runtime_harvest.js``），
method 只有真实请求才算数。脚本给出 ``confirmed`` 就等于把猜测写进契约字段，
下游会拿它当事实用——这是本仓库反复踩过的坑（见 SKILL.md 的 FM-AR2）。

用法::

    python scripts/harvest_static.py --input BUNDLE_DIR --out OUTDIR/endpoints.static.jsonl

除 ``--out`` 指向的文件外，本脚本不写任何其它路径。
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Sequence

LOGGER = logging.getLogger("api-recon.harvest_static")

#: 参与抽取的扩展名。``.map`` 单独列出：sourcemap 的 ``sources`` 里往往带原始目录名，
#: 对「这个站有几个模块」这种判断比压缩代码有用得多。
DEFAULT_EXTS: tuple[str, ...] = (".js", ".mjs", ".map", ".json", ".html")

#: 前缀白名单：命中才留下。默认覆盖 REST / BFF / GraphQL 三类常见前缀。
DEFAULT_ALLOW: tuple[str, ...] = ("/api", "/rest", "/bff", "/graphql", "/v1", "/v2")

#: 前缀黑名单：静态资源与图标目录，永远不是接口。黑名单优先级高于白名单。
DEFAULT_DENY: tuple[str, ...] = (
    "/static", "/assets", "/img", "/images", "/fonts", "/media", "/favicon",
)

#: 单文件读取上限（字节）。超过就整文件跳过并计数，不做「只读前半段」——
#: 半段文本里抽出的正则命中无法判断是否被截断，宁可不抽。
DEFAULT_MAX_FILE_BYTES = 5_242_880

#: 路径候选的正则组。顺序有意义：先窄后宽，同一候选被前一条命中就不再被后一条重复计。
PATH_PATTERNS: tuple[re.Pattern[str], ...] = (
    # 双引号/单引号内的绝对路径，允许模板占位符与查询串
    re.compile(r"""["'](/[A-Za-z0-9_][A-Za-z0-9_./{}$:%?=&-]*)["']"""),
    # 反引号模板字符串内的路径
    re.compile(r"""`(/[A-Za-z0-9_][A-Za-z0-9_./{}$:%-]*)`"""),
    # 对象字面量：KEY: "/path"
    re.compile(r"""[A-Za-z_][A-Za-z0-9_]*\s*:\s*["'](/[A-Za-z0-9_][A-Za-z0-9_./{}$:-]*)["']"""),
    # fetch("...") / axios.get("...")
    re.compile(r"""(?:fetch|\.get|\.post|\.put|\.patch|\.delete)\(\s*["'`](/[^"'`\s]{2,200})["'`]"""),
)

#: 明显不是路径的片段（协议相对、双斜杠、纯扩展名）。
REJECT_FRAGMENTS: tuple[str, ...] = ("//", "/>", "*/", "/\\", ".js", ".css", ".png", ".svg")


@dataclass(frozen=True)
class Candidate:
    """一条静态候选。字段与 ``endpoints.jsonl`` 的公共部分对齐，但不含运行期字段。"""

    path: str
    file: str
    line: int
    pattern: str
    confidence: str = "hint"

    @property
    def src(self) -> str:
        """证据定位串：``相对路径#L行号``，报告里直接引用这一串。"""
        return f"{self.file}#L{self.line}"

    def to_dict(self) -> dict[str, object]:
        return {
            "method": None,
            "path": self.path,
            "path_template": self.path,
            "file": self.file,
            "line": self.line,
            "pattern": self.pattern,
            "confidence": self.confidence,
            "src": self.src,
        }


@dataclass
class HarvestConfig:
    """一次抽取的全部参数（与命令行一一对应）。"""

    input_dir: Path
    out_path: Path
    exts: tuple[str, ...] = DEFAULT_EXTS
    allow: tuple[str, ...] = DEFAULT_ALLOW
    deny: tuple[str, ...] = DEFAULT_DENY
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
    limit_per_file: int = 400
    mode: str = "static"
    stats: dict[str, int] = field(default_factory=dict)


def _normalize_prefixes(values: Sequence[str]) -> tuple[str, ...]:
    """把 ``--prefix-allow a,b`` 这类逗号清单规整成去空、补前导斜杠的元组。"""
    out: list[str] = []
    for raw in values:
        for part in str(raw).split(","):
            item = part.strip()
            if not item:
                continue
            if not item.startswith("/"):
                item = "/" + item
            out.append(item.lower())
    return tuple(out)


def passes_filters(path: str, allow: Sequence[str], deny: Sequence[str]) -> bool:
    """前缀过滤：黑名单优先，随后要求命中白名单之一。"""
    lowered = path.lower()
    if any(lowered.startswith(prefix) for prefix in deny):
        return False
    if not allow:
        return True
    return any(lowered.startswith(prefix) for prefix in allow)


def looks_like_path(path: str) -> bool:
    """粗判路径形态：太短、含 ``//``、以静态后缀结尾的一律不是接口。"""
    if len(path) < 2 or len(path) > 200:
        return False
    if any(fragment in path for fragment in REJECT_FRAGMENTS):
        return False
    if path.count("/") < 1:
        return False
    return True


def iter_source_files(root: Path, exts: Sequence[str]) -> Iterator[Path]:
    """递归列出参与抽取的文件（跳过 ``node_modules`` 与隐藏目录）。"""
    if not root.exists():
        return
    if root.is_file():
        yield root
        return
    skip_dirs = {"node_modules", ".git", "__pycache__", ".cache"}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in skip_dirs or part.startswith(".") for part in path.parts):
            continue
        if exts and path.suffix.lower() not in exts:
            continue
        yield path


def extract_from_text(text: str, *, relative: str, config: HarvestConfig) -> list[Candidate]:
    """从一段文本里抽候选：逐行跑正则，天然带行号，便于报告定位。"""
    found: list[Candidate] = []
    seen: set[str] = set()
    if len(found) >= config.limit_per_file:
        return found
    for line_no, line in enumerate(text.splitlines(), start=1):
        if len(line) > 20_000:
            # 压缩代码的「单行文件」很常见：对着 200KB 的一行跑正则会退化成正则回溯地狱，
            # 这里把超长行切片处理，行号仍然可用。
            chunks = (line[index:index + 4_000] for index in range(0, len(line), 4_000))
        else:
            chunks = (line,)
        for chunk in chunks:
            for index, pattern in enumerate(PATH_PATTERNS):
                for match in pattern.finditer(chunk):
                    path = match.group(1)
                    if not looks_like_path(path):
                        continue
                    if not passes_filters(path, config.allow, config.deny):
                        continue
                    if path in seen:
                        continue
                    seen.add(path)
                    found.append(Candidate(path=path, file=relative,
                                           line=line_no, pattern=f"p{index}"))
                    if len(found) >= config.limit_per_file:
                        return found
    return found


def read_text_limited(path: Path, max_bytes: int) -> str | None:
    """读文件；超限或解码后几乎全是二进制就返回 ``None``。

    解码一律 ``errors="replace"``：一个坏字节不该让整轮抽取中断（见 SKILL.md 的通用说明）。
    """
    try:
        size = path.stat().st_size
    except OSError as exc:  # pragma: no cover - 权限/路径竞态
        LOGGER.warning("跳过无法 stat 的文件 %s：%s", path, exc)
        return None
    if size > max_bytes:
        return None
    try:
        raw = path.read_bytes()
    except OSError as exc:  # pragma: no cover
        LOGGER.warning("跳过无法读取的文件 %s：%s", path, exc)
        return None
    if b"\x00" in raw[:4_096]:
        return None
    return raw.decode("utf-8-sig", errors="replace")


def harvest(config: HarvestConfig) -> dict[str, int]:
    """执行一次抽取并写 JSONL，返回计数字典（供调用方判门禁）。"""
    stats = {"files": 0, "skipped_size": 0, "skipped_binary": 0, "candidates": 0}
    roots = config.input_dir
    config.out_path.parent.mkdir(parents=True, exist_ok=True)
    with config.out_path.open("w", encoding="utf-8", newline="\n") as handle:
        for path in iter_source_files(roots, config.exts):
            relative = path.as_posix()
            try:
                relative = path.relative_to(roots).as_posix()
            except ValueError:
                pass
            text = read_text_limited(path, config.max_file_bytes)
            if text is None:
                if path.stat().st_size > config.max_file_bytes:
                    stats["skipped_size"] += 1
                else:
                    stats["skipped_binary"] += 1
                continue
            stats["files"] += 1
            for candidate in extract_from_text(text, relative=relative, config=config):
                handle.write(json.dumps(candidate.to_dict(), ensure_ascii=False) + "\n")
                stats["candidates"] += 1
    config.stats.update(stats)
    return stats


def build_parser() -> argparse.ArgumentParser:
    """命令行参数（全部占位符入参，不预置任何真实目标）。"""
    parser = argparse.ArgumentParser(
        prog="harvest_static.py",
        description="从 bundle 目录抽静态端点候选（只抽不判，输出 confidence=hint）",
    )
    parser.add_argument("--input", required=True, help="bundle 目录或单个文件（BUNDLE_DIR）")
    parser.add_argument("--out", required=True, help="输出 JSONL（OUTDIR/endpoints.static.jsonl）")
    parser.add_argument("--mode", default="static", choices=("static",), help="保留位，固定 static")
    parser.add_argument("--ext", default=",".join(DEFAULT_EXTS), help="参与抽取的扩展名")
    parser.add_argument("--prefix-allow", action="append", default=[],
                        help="前缀白名单，可逗号分隔，默认 /api,/rest,/bff,/graphql,/v1,/v2")
    parser.add_argument("--prefix-deny", action="append", default=[],
                        help="前缀黑名单，默认 /static,/assets,/img,...")
    parser.add_argument("--max-file-bytes", type=int, default=DEFAULT_MAX_FILE_BYTES,
                        help="单文件读取上限（字节），超限整文件跳过")
    parser.add_argument("--limit-per-file", type=int, default=400, help="单文件候选上限")
    parser.add_argument("--log-level", default="INFO", help="日志级别")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """入口：解析参数 → 抽取 → 写文件 → 用日志报告计数（不 print）。"""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=str(args.log_level).upper(),
                        format="%(levelname)s %(name)s %(message)s")
    config = HarvestConfig(
        input_dir=Path(args.input),
        out_path=Path(args.out),
        exts=tuple(item.strip().lower() for item in str(args.ext).split(",") if item.strip()),
        allow=_normalize_prefixes(args.prefix_allow) or DEFAULT_ALLOW,
        deny=_normalize_prefixes(args.prefix_deny) or DEFAULT_DENY,
        max_file_bytes=int(args.max_file_bytes),
        limit_per_file=int(args.limit_per_file),
        mode=str(args.mode),
    )
    if not config.input_dir.exists():
        LOGGER.error("输入目录不存在：%s", config.input_dir)
        return 2
    stats = harvest(config)
    LOGGER.info("抽完：files=%d candidates=%d skipped_size=%d skipped_binary=%d out=%s",
                stats["files"], stats["candidates"], stats["skipped_size"],
                stats["skipped_binary"], config.out_path)
    if stats["candidates"] == 0:
        # 零候选不是异常退出：可能是「目标没有静态面」。用退出码 3 让上层区分
        # 「抽到了 0 条」与「脚本自己坏了」。
        LOGGER.warning("零候选：确认 bundle 是否已落盘，或前缀白名单是否过窄")
        return 3
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
