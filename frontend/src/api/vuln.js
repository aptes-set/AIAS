import request from '@/utils/request'

const BASE = '/vulns'

export const VULN_LEVELS = [
  { value: 'CRITICAL', label: '严重' },
  { value: 'HIGH', label: '高危' },
  { value: 'MEDIUM', label: '中危' },
  { value: 'LOW', label: '低危' }
]

export const VULN_STATUSES = [
  { value: 'OPEN', label: '待处理' },
  { value: 'CONFIRMED', label: '已确认' },
  { value: 'FIXED', label: '已修复' },
  { value: 'IGNORED', label: '已忽略' }
]

/**
 * 漏洞分页（需要 vuln:list）。
 * 契约：{ code, data: { records, total, current, size } }
 * 查询条件：keyword / level / status / assetId
 */
export function listVulns(params = {}, config = {}) {
  const pageNum = Number(params.pageNum) > 0 ? Number(params.pageNum) : 1
  const pageSize = Number(params.pageSize) > 0 ? Number(params.pageSize) : 20
  return request.get(BASE, { ...config, params: { ...params, pageNum, pageSize } })
}

/** 新增漏洞：{ vulnName, level, status, assetId, description, evidence, fixSuggestion } */
export function createVuln(payload) {
  return request.post(BASE, payload)
}

/** 编辑漏洞：同上 + id（PUT /api/vulns）。 */
export function updateVuln(payload) {
  return request.put(BASE, payload)
}

/** 状态流转：PUT /api/vulns/status { id, status }。 */
export function updateVulnStatus(id, status) {
  return request.put(`${BASE}/status`, { id, status })
}

export function deleteVuln(id) {
  return request.delete(`${BASE}/${id}`)
}

/**
 * 一键入库：把扫描任务 result_json 里明确的问题项重新写成漏洞。
 * 契约返回：{ imported, skipped, taskId }；同 user+vuln_name+task_id 幂等去重。
 */
export function importVulnsFromScan(scanTaskId, config = {}) {
  return request.post(`${BASE}/import-from-scan/${scanTaskId}`, undefined, config)
}
