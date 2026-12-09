"""Command-injection lab: one reflected endpoint and one blind endpoint.

Port 18203.

    GET /ping?host=<h>   reflected: echoes the simulated `ping` output *plus* the
                         output of anything injected after ; | && $( ) or ` `
    GET /dns?host=<h>    blind: records the queried name in a sink (memory list +
                         optional file) and returns nothing about it
    GET /_sink           {"lookups": [...]} - the acceptance-side sink
    GET /_state          mode + counters
    POST /_reset         clear the sink

Why a simulator: the fixture must be deterministic and safe to run inside the test
process (no real /bin/sh), but the acceptance only needs the *behaviour* of a shell
sink: injected commands produce output (reflected) or an out-of-band lookup (blind).

Simulated command set (deterministic, no OS calls):
    id / whoami / uname -a / echo X / cat /etc/passwd / nslookup|dig|host X
Everything else answers `sh: 1: <cmd>: not found`, exactly like a real shell would.
Unsplittable input (spaces, quotes) is treated as an invalid ping target.
"""
from __future__ import annotations

import argparse
import os
import pathlib
import re

from fastapi import FastAPI
from fastapi.responses import JSONResponse

MODES = ("vuln", "safe")

UID_OUTPUT = "uid=1000(labuser) gid=1000(labuser) groups=1000(labuser)"
PASSWD = (
    "root:x:0:0:root:/root:/bin/bash\n"
    "labuser:x:1000:1000:Lab User:/home/labuser:/bin/sh"
)
UNAME = "Linux lab 6.1.0-lab #1 SMP PREEMPT x86_64 GNU/Linux"

_SUBSTITUTION = re.compile(r"\$\(([^)]*)\)|`([^`]*)`")
_SEPARATOR = re.compile(r";|&&|\|\||\||\n")
_VALID_TARGET = re.compile(r"^[A-Za-z0-9._-]+$")


def split_injection(value: str) -> tuple[str, list[str]]:
    """拆出 (合法 ping 目标, 被注入的命令列表)。"""
    commands: list[str] = []
    for match in _SUBSTITUTION.finditer(value):
        inner = (match.group(1) or match.group(2) or "").strip()
        if inner:
            commands.append(inner)
    rest = _SUBSTITUTION.sub("", value)
    parts = _SEPARATOR.split(rest)
    target = (parts[0] or "").strip()
    commands.extend(part.strip() for part in parts[1:] if part.strip())
    return target, commands


def create_app(mode: str | None = None) -> FastAPI:
    mode = (mode or os.getenv("LAB_MODE") or "vuln").strip().lower()
    if mode not in MODES:
        raise ValueError(f"LAB_MODE must be vuln|safe, got {mode!r}")
    sink_file = os.getenv("LAB_SINK_FILE") or ""

    app = FastAPI(title=f"cmdi-lab-{mode}", docs_url=None, redoc_url=None)
    state: dict = {"sink": [], "pings": 0, "dns": 0}

    def record_lookup(name: str) -> None:
        state["sink"].append(name)
        if sink_file:
            path = pathlib.Path(sink_file)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(name + "\n")

    def run_command(command: str) -> str:
        text = command.strip()
        if not text:
            return ""
        head = text.split()[0]
        if text == "id":
            return UID_OUTPUT
        if text == "whoami":
            return "labuser"
        if head == "uname":
            return UNAME
        if head == "echo":
            return text[5:].strip("'\" ")
        if text.startswith("cat /etc/passwd"):
            return PASSWD
        if head in ("nslookup", "dig", "host"):
            args = [part for part in text.split()[1:] if not part.startswith("-")]
            if args:
                record_lookup(args[-1])
            return "Server: 127.0.0.1\nAddress: 127.0.0.1#53"
        return f"sh: 1: {head}: not found"

    def ping_output(target: str) -> str:
        if not target or not _VALID_TARGET.match(target):
            return "ping: invalid host name"
        return (
            f"PING {target} ({target}): 56 data bytes\n"
            f"64 bytes from {target}: icmp_seq=0 ttl=64 time=0.041 ms\n"
            "\n--- %s ping statistics ---\n"
            "1 packets transmitted, 1 packets received, 0.0%% packet loss" % target
        )

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True, "lab": "cmdi", "mode": mode}

    @app.get("/_state")
    async def state_view() -> dict:
        return {"mode": mode, **state, "sink_file": sink_file}

    @app.get("/_sink")
    async def sink_view() -> dict:
        return {"lookups": list(state["sink"])}

    @app.post("/_reset")
    async def reset() -> dict:
        state["sink"].clear()
        state["pings"] = 0
        state["dns"] = 0
        return {"ok": True}

    @app.get("/ping")
    async def ping(host: str = "") -> JSONResponse:
        state["pings"] += 1
        if mode == "safe":
            if not _VALID_TARGET.match(host or ""):
                return JSONResponse(
                    {"ok": False, "error": "invalid host"}, status_code=400
                )
            return JSONResponse({"ok": True, "host": host, "output": ping_output(host)})
        target, commands = split_injection(host)
        output = ping_output(target)
        for command in commands:
            extra = run_command(command)
            if extra:
                output += "\n" + extra
        return JSONResponse({"ok": True, "host": host, "output": output})

    @app.get("/dns")
    async def dns(host: str = "") -> JSONResponse:
        state["dns"] += 1
        if mode == "safe":
            if not _VALID_TARGET.match(host or ""):
                return JSONResponse(
                    {"ok": False, "error": "invalid host"}, status_code=400
                )
            record_lookup(host)
            return JSONResponse({"ok": True, "lookups": len(state["sink"])})
        # 盲型：把整串当查询名交给"解析器"，回显里不带任何执行痕迹
        target, commands = split_injection(host)
        record_lookup(target or host)
        for command in commands:
            run_command(command)
        return JSONResponse({"ok": True, "lookups": len(state["sink"])})

    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18203)
    parser.add_argument("--mode", default=None, choices=list(MODES))
    args = parser.parse_args()
    import uvicorn

    uvicorn.run(create_app(args.mode), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
