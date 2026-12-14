"""路由表与懒加载分片图还原：从 bundle 里抽 ``path → component → chunk``。

端点和路由是两件事：端点表回答「有哪些接口」，路由表回答「该点哪些入口才能让那些接口发出来」。
``runtime_harvest.js`` 的 ``--nav`` 清单就来自本脚本的 ``routes.jsonl``——没有它，
L2 只能靠 ``a[href^="/"]`` 瞎猜，而 SPA 的菜单往往是 ``<div @click>`` 而不是 ``<a href>``。

按框架分四套规则（vue / react / next / angular），``--framework auto`` 时按文件名与
命中数量自动选：命中最多的一套胜出，并列时按 vue > react > next > angular 取靠前的，
因为这个顺序是从「路由声明最显式」到「最隐式」排的，显式的规则误报率更低。

输出两份文件：

* ``routes.jsonl``：一行一条路由，字段 ``path`` / ``component`` / ``chunk`` / ``lazy`` / ``src``。
* ``chunks.json``：``{chunk 名: {hash, referenced_by[]}}``，用于「有没有还没下载的分片」这一判断。

除 ``--out`` 目录外不写任何路径；不执行 bundle 里的代码。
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

LOGGER = logging.getLogger("api-recon.extract_route_map")

DEFAULT_EXTS: tuple[str, ...] = (".js", ".mjs")
MAX_LINE_CHARS = 20_000

#: 每套规则的「路由声明」正则。分组 1/2 依次是 path 与 component（拿不到就空）。
FRAMEWORK_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "vue": (
        re.compile(r"""path\s*:\s*["'](/[^"']*)["']\s*,\s*(?:name\s*:\s*["']([^"']+)["'])?"""),
        re.compile(r"""component\s*:\s*\(\s*\)\s*=>\s*import\(\s*["']([^"']+)["']"""),
        re.compile(r"""name\s*:\s*["']([A-Za-z0-9_]+)["']\s*,\s*path\s*:\s*["'](/[^"']*)["']"""),
    ),
    "react": (
        re.compile(r"""<Route[^>]*path=["'](/[^"']*)["']"""),
        re.compile(r"""path\s*:\s*["'](/[^"']*)["']\s*,\s*(?:element|component)\s*:\s*([A-Za-z0-9_]+)"""),
        re.compile(r"""lazy\s*:\s*\(\s*\)\s*=>\s*import\(\s*["']([^"']+)["']"""),
    ),
    "next": (
        re.compile(r"""["'](/_next/static/[a-z]+/[^"']+\.js)["']"""),
        re.compile(r"""["'](/[A-Za-z0-9_\-\[\]]{1,120})["']\s*:\s*\(\)\s*=>\s*import"""),
    ),
    "angular": (
        re.compile(r"""path\s*:\s*["']([^"']+)["']\s*,\s*component\s*:\s*([A-Za-z0-9_]+)"""),
        re.compile(r"""canActivate\s*:\s*\[([A-Za-z0-9_,\s]+)\]"""),
    ),
}

#: 分片命名：``orders.8f3a2b1c.js`` / ``chunk-orders.8f3a2b1c.js``。
CHUNK_PATTERN = re.compile(r"""["']?([A-Za-z0-9_\-]+)\.([0-9a-f]{6,})\.js["']?""")

#: 明显不是路由的「路径」：静态后缀、图标、字体。
NOT_ROUTE_SUFFIX = (".js", ".css", ".png", ".svg", ".woff", ".woff2", ".ico", ".map")


@dataclass(frozen=True)
class Route:
    """一条路由声明。``lazy`` 为真时必须在运行时被真实触发过一次。"""

    path: str
    component: str = ""
    chunk: str = ""
    lazy: bool = False
    framework: str = "unknown"
    file: str = ""
    line: int = 0

    @property
    def src(self) -> str:
        return f"{self.file}#L{self.line}"

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "component": self.component,
            "chunk": self.chunk,
            "lazy": self.lazy,
            "framework": self.framework,
            "src": self.src,
        }


@dataclass
class RouteMap:
    """一次还原的全部结果。"""

    routes: list[Route] = field(default_factory=list)
    chunks: dict[str, dict[str, object]] = field(default_factory=dict)
    framework: str = "unknown"
    files: int = 0

    def add(self, route: Route) -> None:
        """插入并去重（同一 ``path`` 只保留第一条，后来的只补空字段）。"""
        for existing in self.routes:
            if existing.path == route.path:
                if not existing.component and route.component:
                    object.__setattr__(existing, "component", route.component)
                return
        self.routes.append(route)

    def note_chunk(self, name: str, digest: str, referenced_by: str) -> None:
        item = self.chunks.setdefault(name, {"hash": digest, "referenced_by": []})
        refs = item["referenced_by"]
        if isinstance(refs, list) and referenced_by and referenced_by not in refs and len(refs) < 8:
            refs.append(referenced_by)


def iter_files(root: Path, exts: Sequence[str]) -> Iterator[Path]:
    """列出参与还原的文件。"""
    if root.is_file():
        yield root
        return
    if not root.exists():
        return
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix.lower() in exts:
            yield path


def _iter_lines(text: str) -> Iterator[tuple[int, str]]:
    """按行产出 ``(行号, 片段)``；超长行切片但保留行号（压缩产物常见单行几十万字符）。"""
    for line_no, line in enumerate(text.splitlines(), start=1):
        if len(line) <= MAX_LINE_CHARS:
            yield line_no, line
            continue
        for index in range(0, len(line), MAX_LINE_CHARS):
            yield line_no, line[index:index + MAX_LINE_CHARS]


def detect_framework(texts: Sequence[str]) -> str:
    """按命中数量自动选框架；全零命中时返回 ``unknown``。"""
    scores = {name: 0 for name in FRAMEWORK_PATTERNS}
    for text in texts:
        for name, patterns in FRAMEWORK_PATTERNS.items():
            for pattern in patterns:
                scores[name] += len(pattern.findall(text))
    best = max(scores.items(), key=lambda item: item[1])
    return best[0] if best[1] > 0 else "unknown"


def extract_routes(text: str, *, relative: str, framework: str,
                   limit: int = 400) -> list[Route]:
    """从一段文本抽路由。``path`` 为空但抓到分片时，写一条 ``chunk`` 记录供分片图使用。"""
    out: list[Route] = []
    patterns = FRAMEWORK_PATTERNS.get(framework, ())
    for line_no, chunk in _iter_lines(text):
        if len(out) >= limit:
            break
        for pattern in patterns:
            for match in pattern.finditer(chunk):
                groups = [g or "" for g in match.groups()]
                primary = groups[0] if groups else ""
                secondary = groups[1] if len(groups) > 1 else ""
                if primary.startswith("/") and not primary.endswith(NOT_ROUTE_SUFFIX):
                    out.append(Route(path=primary, component=secondary,
                                     framework=framework, file=relative, line=line_no))
                elif primary and secondary.startswith("/"):
                    out.append(Route(path=secondary, component=primary,
                                     framework=framework, file=relative, line=line_no))
                elif primary.startswith("/_next/") or primary.endswith(".js"):
                    out.append(Route(path="", chunk=primary, lazy=True,
                                     framework=framework, file=relative, line=line_no))
    return out


def collect(root: Path, *, framework: str = "auto", exts: Sequence[str] = DEFAULT_EXTS,
            limit: int = 400) -> RouteMap:
    """主流程：读文件 → 选框架 → 抽路由 → 汇总分片图。"""
    result = RouteMap()
    paths = list(iter_files(root, exts))
    texts: list[tuple[str, str]] = []
    for path in paths:
        try:
            # ``utf-8-sig``：Windows 侧存盘常带 BOM，BOM 会让第一条路由的 path 前多一个字符
            text = path.read_text("utf-8-sig", errors="replace")
        except OSError as exc:  # pragma: no cover
            LOGGER.warning("跳过不可读文件 %s：%s", path, exc)
            continue
        result.files += 1
        try:
            relative = path.relative_to(root).as_posix()
        except ValueError:
            relative = path.as_posix()
        texts.append((relative, text))
    chosen = detect_framework([text for _rel, text in texts]) if framework == "auto" else framework
    result.framework = chosen
    for relative, text in texts:
        for route in extract_routes(text, relative=relative, framework=chosen, limit=limit):
            if route.path:
                result.add(route)
            if route.chunk:
                for match in CHUNK_PATTERN.finditer(route.chunk):
                    result.note_chunk(match.group(1), match.group(2), route.path or relative)
    return result


def write_outputs(result: RouteMap, outdir: Path) -> dict[str, int]:
    """落盘 ``routes.jsonl`` 与 ``chunks.json``，返回计数。"""
    outdir.mkdir(parents=True, exist_ok=True)
    routes_path = outdir / "routes.jsonl"
    with routes_path.open("w", encoding="utf-8", newline="\n") as handle:
        for route in result.routes:
            handle.write(json.dumps(route.to_dict(), ensure_ascii=False) + "\n")
    chunks_path = outdir / "chunks.json"
    chunks_path.write_text(json.dumps(result.chunks, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    return {"routes": len(result.routes), "chunks": len(result.chunks)}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="extract_route_map.py",
        description="从 bundle 还原路由表与懒加载分片图（不执行 JS）",
    )
    parser.add_argument("--input", required=True, help="bundle 目录（BUNDLE_DIR）")
    parser.add_argument("--out", required=True, help="输出目录（OUTDIR）")
    parser.add_argument("--framework", default="auto",
                        choices=("auto", "vue", "react", "next", "angular"))
    parser.add_argument("--ext", default=",".join(DEFAULT_EXTS))
    parser.add_argument("--limit", type=int, default=400, help="单文件路由上限")
    parser.add_argument("--log-level", default="INFO")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """入口：还原 → 落盘 → 日志报告。"""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=str(args.log_level).upper(),
                        format="%(levelname)s %(name)s %(message)s")
    root = Path(args.input)
    if not root.exists():
        LOGGER.error("输入目录不存在：%s", root)
        return 2
    exts = tuple(item.strip().lower() for item in str(args.ext).split(",") if item.strip())
    result = collect(root, framework=str(args.framework), exts=exts, limit=int(args.limit))
    counts = write_outputs(result, Path(args.out))
    LOGGER.info("还原完成：framework=%s files=%d routes=%d chunks=%d",
                result.framework, result.files, counts["routes"], counts["chunks"])
    if result.framework == "unknown":
        LOGGER.warning("框架未识别：把所有规则都关掉了。请用 --framework 显式指定")
        return 3
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
