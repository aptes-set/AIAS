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
