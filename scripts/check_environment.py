#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Sentinel-X V4.0 环境检查脚本

检查项：CPU / 内存 / 磁盘 / Python / Node / npm / Docker / Docker Compose /
        Git / MySQL 客户端 / Redis 客户端 / 端口占用(80/443/3306/6379等) / 环境变量(.env)

输出：终端逐项 PASS / FAIL / WARN（WARN 仅用于可选或建议项），全部通过退出码 0。
      --json 模式额外向 stderr 输出 JSON 报告，配合重定向生成报告文件：
        python scripts/check_environment.py --json 2> release/reports/environment-report.json
用法：在 projects 根目录执行  python scripts/check_environment.py [--json]
"""
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time

IS_WIN = os.name == "nt"
results = []


def run(cmd, timeout=15):
    """执行命令并返回 (成功, 输出)。找不到命令返回 (False, '')。"""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           shell=IS_WIN)
        out = (p.stdout or "") + (p.stderr or "")
        return p.returncode == 0, out.strip()
    except (OSError, subprocess.TimeoutExpired):
        return False, ""


def record(name, ok, detail="", required=True):
    status = "PASS" if ok else ("FAIL" if required else "WARN")
    results.append((status, name, detail))
    mark = {"PASS": "[PASS]", "FAIL": "[FAIL]", "WARN": "[WARN]"}[status]
    print(f"{mark} {name}" + (f" —— {detail}" if detail else ""))
    return ok


def version_ge(text, minimum):
    nums = re.findall(r"\d+", text or "")
    if not nums:
        return False
    got = tuple(int(n) for n in nums[:3])
    return got >= minimum


def check_port(port):
    """端口被占用返回 True。"""
    for fam in (socket.AF_INET, socket.AF_INET6):
        try:
            s = socket.socket(fam, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("", port))
                s.close()
                return False
            except OSError:
                return True
            finally:
                try:
                    s.close()
                except Exception:
                    pass
        except OSError:
            continue  # 该协议族不可用（如无 IPv6），尝试下一个
    return False


def total_memory_gb():
    """跨平台读取物理内存总量（GB），失败返回 None。"""
    try:
        import psutil
        return psutil.virtual_memory().total / 1024 ** 3
    except ImportError:
        pass
    if os.name == "nt":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return stat.ullTotalPhys / 1024 ** 3
        except Exception:
            pass
    elif os.path.isfile("/proc/meminfo"):
        try:
            with open("/proc/meminfo", encoding="ascii") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        return int(line.split()[1]) / 1024 ** 2
        except (OSError, ValueError, IndexError):
            pass
    elif sys.platform == "darwin":
        ok, out = run(["sysctl", "-n", "hw.memsize"])
        if ok and out.isdigit():
            return int(out) / 1024 ** 3
    return None


def main():
    print("=" * 60)
    print("Sentinel-X V4.0 环境检查")
    print("=" * 60)

    # ---- 硬件资源 ----
    cpu = os.cpu_count() or 0
    record("CPU 核心数 >= 4（建议值）", cpu >= 4, f"当前 {cpu} 逻辑核心", required=False)

    mem_gb = total_memory_gb()
    if mem_gb is None:
        record("内存容量", None, "无法探测物理内存（不阻塞）", required=False)
    elif mem_gb < 2:
        record("内存容量 >= 2 GB", False, f"当前 {mem_gb:.1f} GB，全栈启动可能 OOM")
    elif mem_gb < 4:
        record("内存容量 >= 4 GB（建议值）", None,
               f"当前 {mem_gb:.1f} GB，可运行但引擎并发建议调低", required=False)
    else:
        record("内存容量 >= 4 GB", True, f"当前 {mem_gb:.1f} GB")

    # ---- Python ----
    v = sys.version_info
    record("Python >= 3.9", v >= (3, 9), f"当前 {v.major}.{v.minor}.{v.micro}")

    # ---- Node / npm ----
    node = shutil.which("node")
    if node:
        ok, out = run(["node", "--version"])
        record("Node.js 已安装", ok, out.splitlines()[0] if out else "")
        record("Node.js >= 18（前端构建要求 >= 20.19）",
               version_ge(out, (20, 19, 0)) or version_ge(out, (18, 0, 0)),
               "建议 Node 22（Vite 8 官方要求 >= 20.19）")
    else:
        record("Node.js 已安装", False, "未找到 node 命令（Docker 构建不依赖本机 Node，可忽略）",
               required=False)

    npm = shutil.which("npm")
    if npm:
        ok, out = run(["npm", "--version"])
        record("npm 已安装", ok, out.splitlines()[0] if out else "")
    else:
        record("npm 已安装", False, "未找到 npm 命令（Docker 构建不依赖本机 npm，可忽略）",
               required=False)

    # ---- Docker / Compose ----
    docker = shutil.which("docker")
    if docker:
        ok, out = run(["docker", "--version"])
        record("Docker 已安装", ok, out.splitlines()[0] if out else "")
        ok2, _ = run(["docker", "info"])
        record("Docker 守护进程运行中", ok2,
               "" if ok2 else "Docker 已安装但未运行（Windows: 启动 Docker Desktop；Linux: sudo systemctl start docker）")
        ok3, out3 = run(["docker", "compose", "version"])
        if ok3:
            record("Docker Compose v2", True, out3.splitlines()[0])
        else:
            ok4, out4 = run(["docker-compose", "--version"])
            record("Docker Compose v2", ok4,
                   (out4.splitlines()[0] if out4 else "") + "（建议 v2.20+，additional_contexts 依赖）")
    else:
        record("Docker 已安装", False, "未找到 docker 命令，部署前必须安装")

    # ---- Git ----
    git = shutil.which("git")
    if git:
        ok, out = run(["git", "--version"])
        record("Git 已安装", ok, out.splitlines()[0] if out else "")
    else:
        record("Git 已安装", False, "未找到 git 命令，源码拉取依赖 Git")

    # ---- MySQL / Redis 客户端（可选，容器化部署不强制） ----
    record("MySQL 客户端", shutil.which("mysql") is not None,
           "本机直连调试用；容器化部署由 mysql:8.0 镜像提供", required=False)
    record("Redis 客户端", shutil.which("redis-cli") is not None,
           "本机直连调试用；容器化部署由 redis:7 镜像提供", required=False)

    # ---- 端口（部署前应空闲） ----
    print("---- 端口 ----")
    ports = {
        80: "前端 HTTP", 443: "前端 HTTPS", 8080: "后端(本机回环)",
        8100: "AI 中台(内部)", 3306: "MySQL(内部)", 6379: "Redis(内部)",
        5672: "RabbitMQ(内部)", 9090: "Prometheus(可选)", 3000: "Grafana(可选)",
    }
    for port, name in ports.items():
        occupied = check_port(port)
        record(f"端口 {port}（{name}）", not occupied,
               "已占用" if occupied else "空闲",
               required=False)  # 占用不直接 FAIL：可能是本系统容器在运行

    # ---- 磁盘 ----
    print("---- 磁盘 ----")
    for path in {os.getcwd(), os.path.expanduser("~")}:
        usage = shutil.disk_usage(path)
        free_gb = usage.free / 1024 ** 3
        record(f"磁盘空间（{path}）", free_gb >= 20,
               f"剩余 {free_gb:.1f} GB（要求 >= 20 GB）")

    # ---- 环境变量 .env ----
    print("---- 环境变量 ----")
    candidates = [
        os.path.join(os.getcwd(), ".env"),
        os.path.join(os.getcwd(), "sentinel-docker", ".env"),
        os.path.join(os.getcwd(), "..", "sentinel-docker", ".env"),
    ]
    env_file = next((p for p in candidates if os.path.isfile(p)), None)
    if env_file is None:
        record(".env 已创建", None, "未找到 .env（部署脚本会自动生成）", required=False)
    else:
        required_keys = [
            "MYSQL_ROOT_PASSWORD", "MYSQL_DATABASE", "MYSQL_USER", "MYSQL_PASSWORD",
            "REDIS_PASSWORD", "RABBITMQ_DEFAULT_USER", "RABBITMQ_DEFAULT_PASS",
            "JWT_SECRET", "SOURCE_DIR",
        ]
        values = {}
        with open(env_file, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line.strip())
                if m:
                    values[m.group(1)] = m.group(2)
        missing = [k for k in required_keys if not values.get(k)]
        placeholder = [k for k, val in values.items() if val.startswith("ChangeMe_")]
        record(f".env 必填项完整（{os.path.relpath(env_file)}）", not missing,
               "缺失: " + ", ".join(missing) if missing else f"{len(required_keys)} 项齐全")
        record(".env 无 ChangeMe_ 占位符残留", not placeholder,
               "待替换: " + ", ".join(placeholder[:5]) if placeholder else "已全部填充")

    # ---- 汇总 ----
    print("=" * 60)
    fail = [r for r in results if r[0] == "FAIL"]
    warn = [r for r in results if r[0] == "WARN"]
    passed = [r for r in results if r[0] == "PASS"]
    print(f"结果: 通过 {len(passed)} / 失败 {len(fail)} / 警告 {len(warn)}")
    if fail:
        print("未通过项：")
        for _, name, detail in fail:
            print(f"  - {name}" + (f"（{detail}）" if detail else ""))
        print("结论: FAIL")
        return 1
    print("结论: PASS" + ("（含警告，见上方 [WARN] 项）" if warn else ""))

    # ---- JSON 报告：--json 模式下输出到 stderr，
    #      由重定向落盘（脚本本身不做文件写入）：
    #      python scripts/check_environment.py --json 2> release/reports/environment-report.json
    if "--json" in sys.argv:
        report = {
            "tool": "check_environment.py",
            "release": "4.0.0",
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "host": {
                "hostname": platform.node(),
                "system": platform.system(),
                "release": platform.release(),
                "machine": platform.machine(),
                "python": platform.python_version(),
                "cpu_logical_cores": os.cpu_count() or 0,
                "total_memory_gb": round(mem_gb, 2) if mem_gb else None,
            },
            "checks": [
                {"name": name, "status": status, "detail": detail}
                for status, name, detail in results
            ],
            "summary": {
                "pass": len(passed),
                "fail": len(fail),
                "warn": len(warn),
                "result": "FAIL" if fail else "PASS",
            },
        }
        print(json.dumps(report, ensure_ascii=False, indent=2), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
