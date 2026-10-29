import request from '@/utils/request'

/** 6.0 四 Agent 闭环（Orchestrator）API */

export function startOrchestrator(data) {
  return request.post('/ai/orchestrator/start', data)
}

export function listOrchestratorTasks() {
  return request.get('/ai/orchestrator/tasks')
}

export function getOrchestratorTask(taskId, since = 0) {
  return request.get(`/ai/orchestrator/${taskId}`, { params: { since } })
}

export function stopOrchestratorTask(taskId) {
  return request.post(`/ai/orchestrator/${taskId}/stop`)
}

/** CP-9 · 9.2：任务 DAG（节点 / 边 / 分支树） */
export function getOrchestratorDag(taskId) {
  return request.get(`/ai/orchestrator/${taskId}/dag`)
}

/** CP-4：分支规划预览（纯本地逻辑，不访问目标） */
export function planOrchestratorBranches(data) {
  return request.post('/ai/orchestrator/plan', data)
}

/** CP-4：JWT 静态分析 */
export function analyzeJwtToken(data) {
  return request.post('/ai/orchestrator/jwt/analyze', data)
}

/** CP-5：confirmed finding → ATT&CK 攻击链 */
export function buildOrchestratorAttackChain(data) {
  return request.post('/ai/orchestrator/attack-chain', data)
}
