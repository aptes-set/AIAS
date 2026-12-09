/**
 * 越权验证提示（`authz_need_detected`）的前端状态。
 *
 * 事件来源与 `decision_frame` / `tool_route` 完全相同：task_event 流
 * （SSE `/v1/tasks/{id}/events/stream` 或轮询 `/v1/tasks/{id}/events`）。
 * `TaskDetailView` 的 `events` 数组是唯一数据源，这里只做两件事：
 *   1. 从事件列表里挑出**最后一条** `authz_need_detected`（extractAuthzHint）；
 *   2. 记住用户「不再提示」的选择（localStorage.authz_hint_dismissed）。
 *
 * 后端 payload 契约（ai-platform/app/runtime/authz_hint.py）：
 *   {"reason": "required_capability=authz.idor; object_id_in_endpoint",
 *    "endpoint": "http://127.0.0.1:18182/api/users/bob/orders",
 *    "suggested": "add_second_session"}
 *
 * 渲染在 AuthPanel 里的一条提示条（不是弹窗）：前端只做提示与一键加账号，
 * 是否真的越权由后端 authz_compare 判定。
 */
import { parsePayload } from '@/utils/taskState'

export const AUTHZ_HINT_EVENT = 'authz_need_detected'
export const AUTHZ_HINT_DISMISS_KEY = 'authz_hint_dismissed'

function storage() {
  try {
    return globalThis.localStorage || null
  } catch {
    // 隐私模式下访问 localStorage 本身就会抛
    return null
  }
}

/** 用户是否选过「不再提示」（跨刷新有效）。 */
export function readAuthzHintDismissed() {
  try {
    return storage()?.getItem(AUTHZ_HINT_DISMISS_KEY) === '1'
  } catch {
    return false
  }
}

/** 记住「不再提示」：刷新后 hint 不再渲染。 */
export function dismissAuthzHint() {
  try {
    storage()?.setItem(AUTHZ_HINT_DISMISS_KEY, '1')
  } catch {
    /* 存储不可用就只在本次会话内生效 */
  }
}

/** 清掉「不再提示」（排查/重新开启用，UI 不直接暴露）。 */
export function resetAuthzHintDismissed() {
  try {
    storage()?.removeItem(AUTHZ_HINT_DISMISS_KEY)
  } catch {
    /* 忽略 */
  }
}

/**
 * 从事件列表里取最后一条 `authz_need_detected`，返回面板要渲染的形态。
 * 没有该事件时返回 null（→ 提示条不渲染）。
 *
 * @param {Array<{seq?:number,type?:string,payload?:any}>} events
 * @returns {{seq:number|null,endpoint:string,reason:string,suggested:string}|null}
 */
export function extractAuthzHint(events) {
  if (!Array.isArray(events)) return null
  for (let index = events.length - 1; index >= 0; index -= 1) {
    const event = events[index]
    if (event?.type !== AUTHZ_HINT_EVENT) continue
    const payload = parsePayload(event.payload) || {}
    const endpoint = String(payload.endpoint || payload.url || '').trim()
    return {
      seq: event.seq == null ? null : Number(event.seq),
      endpoint: endpoint || '（后端未提供端点）',
      reason: String(payload.reason || ''),
      suggested: String(payload.suggested || 'add_second_session')
    }
  }
  return null
}
