"""验证码暂停的语义化（批 1 / 审计 NEW-03）。

问题链路：
  `_dispatch_http_request` 命中验证码时返回 `{"__pause__": {...}}`；
  只有**旧** planner 认这个键，新 ReasoningRuntime 不认 →
  observation 变成「ok=true、data 全 null」的假证据（生产库里 144 条证据里就混着这种）。

这里只做一件事：把 observation 里的 `pause` 翻译成
  ok=False + error=captcha_required + hint + 保留原响应
让「工具失败」「网络不可判定」「等人接管」三种语义分开。

状态机侧由 worker 负责（waiting_captcha → 人工 → finish → running），
本模块不碰状态、不发事件、不联网。
"""
from __future__ import annotations

from typing import Any

CAPTCHA_ERROR = "captcha_required"
CAPTCHA_HINT = (
    "该页面有验证码，继续盲打不会成功。请走人工登录移交"
    "（login_handoff 或 POST /tasks/{id}/login-handoff/auto），"
    "人完成后用 /tasks/{id}/login-handoff/finish 回填登录态。"
)


def pause_of(observation: dict[str, Any]) -> dict[str, Any] | None:
    pause = (observation or {}).get("pause")
    return pause if isinstance(pause, dict) and pause else None


def apply(observation: dict[str, Any]) -> bool:
    """就地改写 observation；返回 True 表示"这是一次验证码暂停"。"""
    pause = pause_of(observation)
    if not pause:
        return False
    observation["ok"] = False
    observation["error"] = CAPTCHA_ERROR
    observation["hint"] = CAPTCHA_HINT
    observation["pause"] = pause
    payload = pause.get("payload") if isinstance(pause.get("payload"), dict) else {}
    kind = str(pause.get("kind") or pause.get("type") or payload.get("kind")
               or pause.get("reason") or "unknown")
    reason = str(pause.get("reason") or "").strip()
    observation["summary"] = f"{CAPTCHA_ERROR}: kind={kind}" + (f" reason={reason[:160]}" if reason else "")
    # 响应照旧保留（url/status/headers/body_preview），暂停不等于没有证据
    data = observation.get("data")
    if isinstance(data, dict):
        data.setdefault("paused", True)
    return True


def is_captcha_wait(observation: dict[str, Any]) -> bool:
    return str((observation or {}).get("error") or "") == CAPTCHA_ERROR
