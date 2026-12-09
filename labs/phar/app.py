"""phar lab: any-extension upload + a trigger that simulates phar metadata unserialize.

Port 18202.

    POST /upload?name=x.phar   raw body, any extension accepted -> {ok, name, size}
    GET  /run?file=x.phar      takes the serialized metadata out of the uploaded
                               bytes, unserializes it and runs the harmless action
                               named in the payload -> {triggered, payload, effect}
    GET  /_state               mode + stored files + hit log
    POST /_reset               clear stored files + hit log
    GET  /health

LAB_MODE
    vuln (default)  the endpoints above are mounted
    noupload        POST /upload answers 404 (and /run still 404s on unknown files):
                    the hunter must report "no upload point" instead of faking success

IMPORTANT: this lab is a *simulation*. It does not run PHP. What it reproduces is the
step that matters for the acceptance: the uploaded bytes carry PHP-serialized metadata,
and the server-side "unserialize" path turns that metadata into an executed action.
The gadget command grammar is shared with app/services/phar_hunter.py:
    touch:<path>   create a file (proves code ran)
    echo:<text>    echo the text back
The mini unserializer below is a local copy on purpose: labs must stay importable
without the ai-platform package (same rule as every other lab in this tree).
"""
from __future__ import annotations

import argparse
import os
import pathlib
import tempfile
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

MODES = ("vuln", "noupload")
HIT_PATH = str(pathlib.Path(tempfile.gettempdir()) / "phar_hit")


# ---------------------------------------------------------------------------
# 极简 PHP 反序列化（子集：N/b/i/d/s/a/O），只为了把元数据读出来
# ---------------------------------------------------------------------------
class UnserializeError(ValueError):
    pass


def _read_value(data: bytes, pos: int) -> tuple[Any, int]:
    if pos >= len(data):
        raise UnserializeError("unexpected end")
    kind = data[pos:pos + 1]
    pos += 1
    if kind == b"N":
        if data[pos:pos + 1] != b";":
            raise UnserializeError("bad N")
        return None, pos + 1
    if data[pos:pos + 1] != b":":
        raise UnserializeError(f"bad marker after {kind!r}")
    pos += 1

    def until(token: bytes) -> bytes:
        nonlocal pos
        found = data.find(token, pos)
        if found < 0:
            raise UnserializeError(f"missing {token!r}")
        chunk = data[pos:found]
        pos = found + len(token)
        return chunk

    if kind == b"b":
        return until(b";") == b"1", pos
    if kind == b"i":
        return int(until(b";")), pos
    if kind == b"d":
        return float(until(b";")), pos
    if kind == b"s":
        length = int(until(b":"))
        if data[pos:pos + 1] != b'"':
            raise UnserializeError("bad string start")
        pos += 1
        raw = data[pos:pos + length]
        if len(raw) != length:
            raise UnserializeError("short string")
        pos += length
        if data[pos:pos + 2] != b'";':
            raise UnserializeError("bad string end")
        return raw.decode("utf-8", "replace"), pos + 2
    if kind == b"a":
        count = int(until(b":"))
        if data[pos:pos + 1] != b"{":
            raise UnserializeError("bad array start")
        pos += 1
        items: dict = {}
        for _ in range(count):
            key, pos = _read_value(data, pos)
            value, pos = _read_value(data, pos)
            items[key] = value
        if data[pos:pos + 1] != b"}":
            raise UnserializeError("bad array end")
        if all(isinstance(key, int) for key in items) and list(items) == list(range(count)):
            return [items[i] for i in range(count)], pos + 1
        return items, pos + 1
    if kind == b"O":
        name_len = int(until(b":"))
        if data[pos:pos + 1] != b'"':
            raise UnserializeError("bad class start")
        pos += 1
        name = data[pos:pos + name_len].decode("utf-8", "replace")
        pos += name_len
        if data[pos:pos + 2] != b'":':
            raise UnserializeError("bad class header")
        pos += 2
        count = int(until(b":"))
        if data[pos:pos + 1] != b"{":
            raise UnserializeError("bad object start")
        pos += 1
        props: dict = {"__class__": name}
        for _ in range(count):
            key, pos = _read_value(data, pos)
            value, pos = _read_value(data, pos)
            props[str(key)] = value
        if data[pos:pos + 1] != b"}":
            raise UnserializeError("bad object end")
        return props, pos + 1
    raise UnserializeError(f"unsupported type {kind!r}")


def php_unserialize(data: bytes) -> Any:
    value, _ = _read_value(data, 0)
    return value


def find_serialized(blob: bytes) -> bytes | None:
    """在 phar 字节流里找第一段完整可解析的序列化数组/对象。"""
    for marker in (b"a:", b"O:"):
        start = blob.find(marker)
        while start >= 0:
            depth = 0
            index = start
            while index < len(blob):
                char = blob[index:index + 1]
                if char == b"{":
                    depth += 1
                elif char == b"}":
                    depth -= 1
                    if depth == 0:
                        candidate = blob[start:index + 1]
                        try:
                            php_unserialize(candidate)
                        except Exception:  # noqa: BLE001
                            break
                        return candidate
                index += 1
            start = blob.find(marker, start + 1)
    return None


def _find_cmd(payload: Any) -> str | None:
    """在反序列化后的对象图里找 gadget 命令字段（模拟属性注入）。"""
    if isinstance(payload, dict):
        for key in ("cmd", "command", "exec"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value
        for value in payload.values():
            found = _find_cmd(value)
            if found:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _find_cmd(item)
            if found:
                return found
    return None


def create_app(mode: str | None = None) -> FastAPI:
    mode = (mode or os.getenv("LAB_MODE") or "vuln").strip().lower()
    if mode not in MODES:
        raise ValueError(f"LAB_MODE must be vuln|noupload, got {mode!r}")
    hit_path = os.getenv("LAB_HIT_PATH") or HIT_PATH

    app = FastAPI(title=f"phar-lab-{mode}", docs_url=None, redoc_url=None)
    state: dict = {"files": {}, "hits": [], "runs": 0, "triggers": 0}

    def run_gadget(cmd: str) -> dict:
        if cmd.startswith("touch:"):
            target = pathlib.Path(cmd.split(":", 1)[1])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("phar gadget executed\n", encoding="utf-8")
            return {"action": "touch", "path": str(target), "effect": "file created"}
        if cmd.startswith("echo:"):
            return {"action": "echo", "value": cmd.split(":", 1)[1]}
        return {"action": "unsupported", "command": cmd}

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True, "lab": "phar", "mode": mode, "hit_path": hit_path}

    @app.get("/_state")
    async def state_view() -> dict:
        return {
            "mode": mode,
            "files": {name: len(blob) for name, blob in state["files"].items()},
            "hits": list(state["hits"]),
            "runs": state["runs"],
            "triggers": state["triggers"],
        }

    @app.post("/_reset")
    async def reset() -> dict:
        state.update({"files": {}, "hits": [], "runs": 0, "triggers": 0})
        return {"ok": True, "mode": mode}

    @app.post("/upload")
    async def upload(request: Request) -> JSONResponse:
        if mode == "noupload":
            return JSONResponse({"error": "not found"}, status_code=404)
        name = request.query_params.get("name") or request.headers.get("x-filename")
        blob = await request.body()
        if not name:
            return JSONResponse({"error": "name is required"}, status_code=400)
        state["files"][name] = blob
        return JSONResponse(
            {"ok": True, "name": name, "size": len(blob), "stored": f"uploads/{name}"}
        )

    @app.get("/run")
    async def run(file: str = "") -> JSONResponse:
        state["runs"] += 1
        blob = state["files"].get(file)
        if not blob:
            return JSONResponse(
                {"error": "not found", "file": file,
                 "known": sorted(state["files"])},
                status_code=404,
            )
        raw = find_serialized(blob)
        if raw is None:
            return JSONResponse(
                {"triggered": False, "detail": "no serialized metadata in file",
                 "file": file},
                status_code=200,
            )
        try:
            payload = php_unserialize(raw)
        except Exception as exc:  # noqa: BLE001
            return JSONResponse(
                {"triggered": False, "detail": f"unserialize failed: {exc}"},
                status_code=200,
            )
        cmd = _find_cmd(payload)
        if not cmd:
            return JSONResponse(
                {"triggered": False, "detail": "no gadget command in metadata",
                 "payload": payload},
                status_code=200,
            )
        effect = run_gadget(cmd)
        state["triggers"] += 1
        state["hits"].append({"file": file, "cmd": cmd, "effect": effect})
        return JSONResponse(
            {
                "triggered": True,
                "gadget": "Cfg::__destruct",
                "file": file,
                "payload": payload,
                "cmd": cmd,
                "effect": effect,
                "hit_path": hit_path,
            }
        )

    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18202)
    parser.add_argument("--mode", default=None, choices=list(MODES))
    args = parser.parse_args()
    import uvicorn

    uvicorn.run(create_app(args.mode), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
