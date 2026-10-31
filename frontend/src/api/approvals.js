import request from '@/utils/request'

/**
 * 审批中心 API（P1 Step 3b）
 *
 * 后端约定：
 *   GET  /api/approvals/pending          待我审批
 *   GET  /api/approvals?taskId=          某任务的审批
 *   GET  /api/approvals/{id}             详情
 *   POST /api/approvals/{id}/decide      {decision: approve|reject, reason}
 */
export function listPendingApprovals() {
  return request.get('/approvals/pending')
}

export function listTaskApprovals(taskId, status) {
  const params = { taskId }
  if (status) params.status = status
  return request.get('/approvals', { params })
}

export function getApproval(id) {
  return request.get(`/approvals/${id}`)
}

export function decideApproval(id, decision, reason = '', scope = 'once') {
  return request.post(`/approvals/${id}/decide`, { decision, reason, scope })
}
