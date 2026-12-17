import request from '@/utils/request'

const BASE = '/v1/tasks'

/**
 * 任务列表（分页）。
 * 契约：{ code, data: { items, total, page, size } }
 */
export function listTasks(params = {}) {
  const page = Number(params.page) > 0 ? Number(params.page) : 1
  const size = Number(params.size) > 0 ? Number(params.size) : 20
  return request.get(BASE, { params: { ...params, page, size } })
}

export function createTask(payload) {
  return request.post(BASE, payload)
}

/** 补充/修改已有任务的授权凭证与授权范围（后端合并写 task_scope + engagementId）。 */
export function updateTaskAuthorization(taskId, payload) {
  return request.put(`${BASE}/${taskId}/authorization`, payload)
}

export function getTask(taskId) {
  return request.get(`${BASE}/${taskId}`)
}

/* ---------------- 事件 / 时间线 / 干预 ---------------- */

export function getTaskEvents(taskId, since = 0) {
  return request.get(`${BASE}/${taskId}/events`, { params: { since } })
}

/**
 * 任务对话消息（分页/增量轮询）。
 * 契约：{ code, data: { items, nextSince, total } }；since 为最后已见消息 id，初始 0。
 */
export function getTaskMessages(taskId, since = 0, limit = 100) {
  return request.get(`${BASE}/${taskId}/messages`, { params: { since, limit } })
}

/** 发送任务消息。响应：{ code, data: <message> }。 */
export function sendTaskMessage(taskId, content) {
  return request.post(`${BASE}/${taskId}/messages`, { content })
}

export function getTaskTimeline(taskId) {
  return request.get(`${BASE}/${taskId}/timeline`, { silent: true })
}

export function sendTaskIntervention(taskId, payload) {
  return request.post(`${BASE}/${taskId}/interventions`, payload)
}

export function stopTask(taskId, reason = 'user requested') {
  return request.post(`${BASE}/${taskId}/stop`, { reason })
}

export function resumeTask(taskId, payload = {}) {
  return request.post(`${BASE}/${taskId}/resume`, payload)
}

/* ---------------- 树 / 攻击链 / 证据 / 报告 ---------------- */

export function getTaskTree(taskId, config = {}) {
  return request.get(`${BASE}/${taskId}/tree`, { silent: true, ...config })
}

export function getTaskFrontier(taskId, config = {}) {
  return request.get(`${BASE}/${taskId}/frontier`, { silent: true, ...config })
}

export function getTaskAttackChain(taskId, config = {}) {
  return request.get(`${BASE}/${taskId}/attack-chain`, { silent: true, ...config })
}

export function getTaskEvidence(taskId, config = {}) {
  return request.get(`${BASE}/${taskId}/evidence`, { silent: true, ...config })
}

export function getTaskEvidenceItem(taskId, evidenceId, config = {}) {
  return request.get(`${BASE}/${taskId}/evidence/${evidenceId}`, { silent: true, ...config })
}

export function getTaskFindings(taskId, config = {}) {
  return request.get(`${BASE}/${taskId}/findings`, { silent: true, ...config })
}

export function getTaskReport(taskId, config = {}) {
  return request.get(`${BASE}/${taskId}/report`, { silent: true, ...config })
}

/**
 * P5：报告 PDF 导出。
 * 后端返回 application/pdf 字节流（鉴权 + 归属校验在后端做），浏览器直接落盘。
 */
export function getTaskReportPdf(taskId) {
  return request.get(`${BASE}/${taskId}/report/pdf`, {
    responseType: 'blob',
    silent: true,
    timeout: 60000
  })
}

/* ---------------- AUTH（按任务的人工登录） ---------------- */

export function getTaskAuthAdapters(taskId) {
  return request.get(`${BASE}/${taskId}/auth/adapters`)
}

export function createTaskAuthChallenge(taskId, adapterId) {
  return request.post(`${BASE}/${taskId}/auth/challenge`, { adapter_id: adapterId })
}

export function refreshTaskAuthCaptcha(taskId, payload) {
  return request.post(`${BASE}/${taskId}/auth/captcha/refresh`, payload)
}

export function sendTaskAuthCode(taskId, payload) {
  return request.post(`${BASE}/${taskId}/auth/send-code`, payload)
}

export function submitTaskAuth(taskId, payload) {
  return request.post(`${BASE}/${taskId}/auth/submit`, payload)
}

export function openTaskBrowser(taskId, url) {
  return request.post(`${BASE}/${taskId}/browser/open`, { url })
}

/* ---------------- 旧 local-login 交接（保留兼容） ---------------- */

export function startLoginHandoff(taskId, payload) {
  return request.post(`${BASE}/${taskId}/login-handoff`, payload)
}

export function showLoginHandoffScreen(taskId, payload) {
  return request.post(`${BASE}/${taskId}/login-handoff/screen`, payload)
}

/** 2A/T4：删除一个画面会话（释放 context + 删除该 label 的 storage_state）。 */
export function closeLoginHandoffScreen(taskId, payload) {
  return request.post(`${BASE}/${taskId}/login-handoff/screen/close`, payload)
}

export function fetchLoginHandoffScreenCookies(taskId, payload) {
  return request.post(`${BASE}/${taskId}/login-handoff/screen/cookies`, payload || {})
}

export function grabLoginHandoffCaptcha(taskId, payload) {
  return request.post(`${BASE}/${taskId}/login-handoff/captcha`, payload)
}

export function refreshLoginHandoff(taskId, payload) {
  return request.post(`${BASE}/${taskId}/login-handoff/refresh`, payload)
}

export function finishLoginHandoff(taskId, payload) {
  return request.post(`${BASE}/${taskId}/login-handoff/finish`, payload)
}

export function answerLoginHandoff(taskId, payload) {
  return request.post(`${BASE}/${taskId}/login-handoff/answer`, payload)
}

/**
 * N-36 后半：跨任务枚举"我用过的登录 label"（不含任何 cookie 明文）。
 * 后端：GET /api/v1/login-handoff/screens -> [{task_id, label, role_tag, usable, ...}]
 */
export function fetchLoginHandoffScreens(params) {
  return request.get('/login-handoff/screens', { params: params || {} })
}

export function fetchLocalLoginCaptcha(taskId) {
  return request.post(`${BASE}/${taskId}/local-login/captcha`)
}

export function submitLocalLogin(taskId, payload) {
  return request.post(`${BASE}/${taskId}/local-login/submit`, payload)
}

export function openBrowserHandoff(taskId, url) {
  return request.post(`${BASE}/${taskId}/browser/open`, { url })
}

export function browserHandoffStatus(taskId, sessionId) {
  return request.post(`${BASE}/${taskId}/browser/status`, { session_id: sessionId })
}

export function closeBrowserHandoff(taskId, sessionId) {
  return request.post(`${BASE}/${taskId}/browser/close`, { session_id: sessionId })
}
