"""engine 内部工具 REST 服务：nuclei / sqlmap（端口 8081，仅 sentinel-net）。"""
from __future__ import annotations
import asyncio, glob, hmac, json, os, shutil, tempfile, time
from aiohttp import web

INTERNAL_TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
MAX_TIMEOUT = 600
DEFAULT_TIMEOUT = 300
TRIVY_FS_ALLOWLIST = tuple(
    x for x in os.getenv("TRIVY_FS_ALLOWLIST", "/app,/tmp").split(",") if x.strip()
)


def _fs_allowed(path: str) -> bool:
    real = os.path.realpath(path)
    return any(real == root or real.startswith(root.rstrip("/") + "/")
               for root in TRIVY_FS_ALLOWLIST)

def _auth(request):
    # P0-4: fail-closed（token 未配置时一律拒绝）
    if not INTERNAL_TOKEN:
        return False
    got = request.headers.get("X-Internal-Token", "")
    return hmac.compare_digest(got.encode("utf-8"), INTERNAL_TOKEN.encode("utf-8"))

async def _run(cmd, timeout, stdin_data=None):
    started = time.time()
    try:
        proc = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.PIPE if stdin_data else asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except FileNotFoundError as e:
        return {"error": f"tool not found: {cmd[0]}", "detail": str(e), "exit_code": -1}
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(input=stdin_data), timeout=timeout)
    except asyncio.TimeoutError:
        try: proc.kill()
        except ProcessLookupError: pass
        await proc.wait()
        return {"error": f"timeout after {timeout}s", "exit_code": -1}
    return {
        "exit_code": proc.returncode,
        "stdout": stdout.decode("utf-8", errors="replace"),
        "stderr": stderr.decode("utf-8", errors="replace"),
        "elapsed_ms": int((time.time() - started) * 1000),
    }

async def handle_health(request):
    from core.protocols.dispatcher import SUPPORTED
    return web.json_response({
        "status": "ok",
        "tools": {t: shutil.which(t) for t in ["nuclei", "sqlmap", "nikto", "nmap", "trivy", "kube-bench", "kubectl"]},
        "protocols": list(SUPPORTED),
    })


async def handle_probe(request):
    """CP-3 纯 Python 协议探测：memcached/snmp/rdp/mssql/ldap/smb。"""
    if not _auth(request): return web.json_response({"error": "unauthorized"}, status=401)
    body = await request.json()
    host = (body.get("host") or "").strip()
    if not host:
        return web.json_response({"error": "host required"}, status=400)
    protocols = body.get("protocols") or None
    if protocols is not None and not isinstance(protocols, list):
        return web.json_response({"error": "protocols must be a list"}, status=400)
    timeout = max(1.0, min(float(body.get("timeout") or 5), 30.0))
    overrides = body.get("ports") or {}
    auth = body.get("auth") if isinstance(body.get("auth"), dict) else None
    try:
        from core.protocols.dispatcher import probe_all
        results = await probe_all(host, protocols, timeout=timeout,
                                  port_overrides=overrides, auth=auth)
    except Exception as e:  # noqa: BLE001
        return web.json_response({"error": f"{type(e).__name__}: {e}"}, status=500)
    findings = [r for r in results if r.get("vulnerable")]
    return web.json_response({
        "host": host,
        "results": results,
        "findings": findings,
        "count": len(findings),
        "capability_note": "detect_only: 认证/利用类探测不在本接口范围",
    })

async def handle_nuclei(request):
    if not _auth(request): return web.json_response({"error": "unauthorized"}, status=401)
    body = await request.json()
    url = (body.get("url") or "").strip()
    if not url: return web.json_response({"error": "url required"}, status=400)
    severity = body.get("severity") or ["critical", "high", "medium"]
    timeout = min(int(body.get("timeout") or DEFAULT_TIMEOUT), MAX_TIMEOUT)
    with tempfile.TemporaryDirectory() as tmp:
        out_file = os.path.join(tmp, "out.jsonl")
        cmd = ["nuclei", "-u", url, "-jsonl", "-o", out_file, "-silent", "-nc",
               "-ud", os.getenv("NUCLEI_TEMPLATES_DIR", "/app/nuclei-templates"),
               "-duc", "-ni", "-stats=false", "-timeout", "5", "-retries", "0"]
        if severity: cmd += ["-severity", ",".join(severity)]
        for t in (body.get("templates") or []): cmd += ["-t", t]
        result = await _run(cmd, timeout, stdin_data=b"Y\n" * 200)
        findings = []
        if os.path.exists(out_file):
            with open(out_file, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try: findings.append(json.loads(line))
                        except Exception: pass
        result["findings"] = findings
        result["count"] = len(findings)
    return web.json_response(result)

async def handle_nikto(request):
    if not _auth(request): return web.json_response({"error": "unauthorized"}, status=401)
    body = await request.json()
    url = (body.get("url") or "").strip()
    if not url: return web.json_response({"error": "url required"}, status=400)
    timeout = min(int(body.get("timeout") or DEFAULT_TIMEOUT), MAX_TIMEOUT)
    with tempfile.TemporaryDirectory() as tmp:
        out_file = os.path.join(tmp, "nikto.txt")
        cmd = ["nikto", "-h", url, "-output", out_file,
               "-nointeractive", "-ask", "no", "-timeout", "10",
               "-maxtime", f"{timeout}s"]
        result = await _run(cmd, timeout)
        findings = []
        if os.path.exists(out_file):
            try:
                with open(out_file, "r", encoding="utf-8", errors="replace") as f:
                    data = json.load(f)
                items = data if isinstance(data, list) else (
                    data.get("vulnerabilities") or data.get("items") or []
                )
                for it in items:
                    if isinstance(it, dict):
                        findings.append(it)
            except Exception:
                pass
        if not findings and os.path.exists(out_file):
            # 老版本 nikto（2.1.5）不支持 -Format json 时，输出实为文本，按 "+ " 行兜底
            try:
                with open(out_file, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        s = line.strip()
                        if s.startswith("+ ") and len(s) > 3:
                            findings.append({"raw": s[2:].strip()})
            except Exception:
                pass
        if not findings:
            # 兜底：nikto stdout 的 "+ ..." 行
            for line in (result.get("stdout") or "").splitlines():
                s = line.strip()
                if s.startswith("+ ") and len(s) > 3:
                    findings.append({"raw": s[2:].strip()})
        result["findings"] = findings
        result["count"] = len(findings)
    return web.json_response(result)


async def handle_sqlmap(request):
    if not _auth(request): return web.json_response({"error": "unauthorized"}, status=401)
    body = await request.json()
    url = (body.get("url") or "").strip()
    if not url: return web.json_response({"error": "url required"}, status=400)
    data = body.get("data") or ""
    cookie = body.get("cookie") or ""
    timeout = min(int(body.get("timeout") or DEFAULT_TIMEOUT), MAX_TIMEOUT)
    with tempfile.TemporaryDirectory() as tmp:
        out_dir = os.path.join(tmp, "out")
        cmd = ["sqlmap", "-u", url, "--batch", "--output-dir", out_dir,
               "--flush-session", "--technique=BEU", "--level=1", "--risk=1",
               "--time-sec=2", "--timeout=10", "--retries=1", "--threads=1",
               "--disable-coloring"]
        if data: cmd += ["--data", data]
        if cookie: cmd += ["--cookie", cookie]
        params = body.get("params") or []
        if params: cmd += ["-p", ",".join(str(p) for p in params)]
        for k, v in (body.get("headers") or {}).items():
            cmd += ["-H", f"{k}: {v}"]
        result = await _run(cmd, timeout, stdin_data=b"Y\n" * 200)
        findings = []
        for log_path in glob.glob(os.path.join(out_dir, "**", "log"), recursive=True):
            try:
                with open(log_path, "r", encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except Exception:
                continue
            if "is vulnerable" in text or "Parameter:" in text:
                findings.append({"source": log_path, "injectable": True, "excerpt": text[-2000:]})
        result["findings"] = findings
        result["count"] = len(findings)
    return web.json_response(result)


async def handle_trivy(request):
    """CP-7.4: trivy 镜像/文件系统/配置扫描（离线 DB）。"""
    if not _auth(request): return web.json_response({"error": "unauthorized"}, status=401)
    body = await request.json()
    target_type = (body.get("target_type") or "fs").strip().lower()
    target = (body.get("target") or "").strip()
    if not target:
        return web.json_response({"error": "target required"}, status=400)
    timeout = min(int(body.get("timeout") or DEFAULT_TIMEOUT), MAX_TIMEOUT)
    from core.vuln_engine import trivy_scanner
    if target_type in ("fs", "config") and not _fs_allowed(target):
        return web.json_response(
            {"error": f"target outside TRIVY_FS_ALLOWLIST: {target}"}, status=403)
    fn = {"image": trivy_scanner.scan_image,
          "fs": trivy_scanner.scan_filesystem,
          "config": trivy_scanner.scan_config}.get(target_type)
    if fn is None:
        return web.json_response({"error": f"unsupported target_type: {target_type}"}, status=400)
    kwargs = {"timeout": timeout}
    if target_type == "image":
        kwargs["insecure"] = bool(body.get("insecure"))
    result = await asyncio.to_thread(fn, target, **kwargs)
    return web.json_response(result)


async def handle_kube_bench(request):
    """CP-7.4: kube-bench CIS benchmark（需节点/集群环境，否则只返回工具状态）。"""
    if not _auth(request): return web.json_response({"error": "unauthorized"}, status=401)
    body = await request.json()
    timeout = min(int(body.get("timeout") or DEFAULT_TIMEOUT), MAX_TIMEOUT)
    from core.vuln_engine import kube_bench
    result = await asyncio.to_thread(kube_bench.run, timeout=timeout,
                                     args_extra=body.get("args") or None)
    return web.json_response(result)

def create_app():
    app = web.Application()
    app.router.add_get("/internal/tool/health", handle_health)
    app.router.add_post("/internal/tool/nuclei", handle_nuclei)
    app.router.add_post("/internal/tool/sqlmap", handle_sqlmap)
    app.router.add_post("/internal/tool/nikto", handle_nikto)
    app.router.add_post("/internal/tool/probe", handle_probe)
    app.router.add_post("/internal/tool/trivy", handle_trivy)
    app.router.add_post("/internal/tool/kube-bench", handle_kube_bench)
    return app

if __name__ == "__main__":
    async def _main():
        app = create_app()
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", 8081)
        await site.start()
        print("tool_server listening on :8081", flush=True)
        await asyncio.Event().wait()
    asyncio.run(_main())