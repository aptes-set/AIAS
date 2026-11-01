import request from '@/utils/request'

/**
 * LLM-Core：默认走 5.0 的 LLM Function Calling 主循环。
 * 原 6.0 Orchestrator 接口保留为显式 legacy，不再作为 AI 测试默认入口。
 */

export function startOrchestrator(data) {
  return request.post('/ai/pentest/start', data)
}

export function listOrchestratorTasks() {
  return request.get('/ai/pentest/tasks')
}

export async function getOrchestratorTask(taskId, since = 0) {
  const [taskResp, eventsResp] = await Promise.all([
    request.get(`/ai/pentest/${taskId}`),
    request.get(`/ai/pentest/${taskId}/events`, { params: { since } })
  ])
  const task = taskResp?.data ?? taskResp ?? {}
  const page = eventsResp?.data ?? eventsResp ?? {}
  const events = Array.isArray(page.events) ? page.events : []
  return {
    code: 200,
    data: {
      ...task,
      events,
      next_since: Number.isFinite(page.next_since)
        ? page.next_since
        : since + events.length,
      total: page.total ?? ((task.events_count || 0) + events.length)
    }
  }
}

export function stopOrchestratorTask(taskId) {
  return request.post(`/ai/pentest/${taskId}/stop`)
}

/** 后端持久化的业务模型/假设/尝试树 */
export function getTaskTree(taskId) {
  return request.get(`/ai/pentest/${taskId}/tree`)
}

/** 浏览器 artifact 目录/文件 */
export function getTaskArtifact(taskId, path = '') {
  return request.get(`/ai/pentest/${taskId}/artifact`, { params: { path } })
}

/** 运行中向 LLM 注入用户干预（不是重启、不是换方向） */
export function interveneOrchestratorTask(taskId, message) {
  return request.post(`/ai/pentest/${taskId}/intervene`, { message })
}

/** 验证码 / 账号 / 审批断点恢复 */
export function resumeOrchestratorTask(taskId, payload) {
  return request.post(`/ai/pentest/${taskId}/resume`, payload || {})
}

/** LLM-Core 暂无 6.0 DAG；返回稳定的空结构，前端不会白屏。 */
export function getOrchestratorDag() {
  return Promise.resolve({ code: 200, data: { source: 'llm-core', nodes: [], edges: [] } })
}

/** 这些是 6.0 的 pure-local 分析辅助，保留供旧页面/调试使用。 */
export function planOrchestratorBranches(data) {
  return request.post('/ai/orchestrator/plan', data)
}

export function analyzeJwtToken(data) {
  return request.post('/ai/orchestrator/jwt/analyze', data)
}

export function buildOrchestratorAttackChain(data) {
  return request.post('/ai/orchestrator/attack-chain', data)
}
