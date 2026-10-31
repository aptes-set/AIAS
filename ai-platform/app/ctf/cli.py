"""P7 CTF 自动编排 CLI：登录 → 选题 → 附件 → solve → 提交。

用法：
  python -m app.ctf.cli --base-url http://127.0.0.1:8080 --username alice \
    --password pw --challenge-id 1 --flag 'flag{demo}'

说明：`--flag` 是演示/手工回填入口；生产自动解题仍由 agent 注入 solve_fn。
密码优先从 CTF_PASSWORD 环境变量读取，避免出现在进程参数里。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os


async def run_ctf_cli(base_url: str, username: str, password: str,
                      challenge_id: str = "", flag: str = "",
                      login_path: str = "/login", list_path: str = "/api/challenges",
                      submit_path: str = "/api/submit",
                      solve_timeout_s: float = 120.0,
                      auto: bool = False) -> dict:
    from app.agent.executor import execute_tool
    from app.ctf.workflow import CTFWorkflow

    solver = None
    if auto:
        from app.ctf.solver import AgentSolver

        solver = AgentSolver(tool_fn=execute_tool, user_id=1, task_id="ctf-cli-auto")

    async def solve(challenge, attachments):
        if solver is not None:
            return await solver.solve(challenge, attachments)
        return flag

    run = await CTFWorkflow(execute_tool, solve_fn=solve, user_id=1,
                            task_id="ctf-cli",
                            solve_timeout_s=solve_timeout_s).run(
        base_url=base_url, username=username, password=password,
        challenge_id=challenge_id, submit_path=submit_path,
        login_path=login_path, list_path=list_path,
    )
    return run.as_dict()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="sentinel-ctf", description="P7 CTF workflow CLI")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--password", default=os.getenv("CTF_PASSWORD", ""))
    parser.add_argument("--challenge-id", default="")
    parser.add_argument("--flag", default="")
    parser.add_argument("--login-path", default="/login")
    parser.add_argument("--list-path", default="/api/challenges")
    parser.add_argument("--submit-path", default="/api/submit")
    parser.add_argument("--solve-timeout", type=float, default=120.0)
    parser.add_argument("--auto", action="store_true", help="use AgentSolver + existing LLM")
    args = parser.parse_args(argv)
    if not args.password:
        parser.error("--password or CTF_PASSWORD required")
    result = asyncio.run(run_ctf_cli(
        args.base_url, args.username, args.password, args.challenge_id,
        args.flag, args.login_path, args.list_path, args.submit_path,
        args.solve_timeout, args.auto,
    ))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") == "submitted" else 2


if __name__ == "__main__":
    raise SystemExit(main())
