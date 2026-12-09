import request from '@/utils/request'

const BASE = '/scan-tasks'
const CRAWLER_BASE = '/crawler'

/**
 * 18 类扫描类型（契约 §7）。
 * value 与 engine/plugins 的 plugin_name 一一对应，后端按 scanType 路由到插件。
 */
export const SCAN_TYPES = [
  { value: 'alive_detect', label: '存活探测' },
  { value: 'port_scan', label: '端口扫描' },
  { value: 'subdomain_scan', label: '子域名扫描' },
  { value: 'web_fingerprint', label: 'Web 指纹识别' },
  { value: 'dir_scan', label: '目录扫描' },
  { value: 'sensitive_file', label: '敏感文件探测' },
  { value: 'http_header', label: 'HTTP 安全头检测' },
  { value: 'cookie_audit', label: 'Cookie 安全审计' },
  { value: 'config_check', label: '配置风险核查' },
  { value: 'api_route', label: '接口路由探测' },
  { value: 'service_version', label: '服务版本识别' },
  { value: 'os_fingerprint', label: 'OS 指纹探测' },
  { value: 'web_crawler', label: '安全爬虫' },
  { value: 'sql_injection', label: 'SQL 注入检测' },
  { value: 'xss', label: 'XSS 检测' },
  { value: 'ssrf', label: 'SSRF 检测' },
  { value: 'unauthorized_access', label: '未授权访问检测' },
  { value: 'info_leak', label: '信息泄露检测' }
]

export function scanTypeLabel(value) {
  const hit = SCAN_TYPES.find((item) => item.value === value)
  return hit ? hit.label : value || '扫描任务'
}

/**
 * 扫描任务分页。
 * 契约：{ code, data: { records, total, current, size } }
 * 查询条件：status / keyword（任务名或目标模糊）
 */
export function listScanTasks(params = {}, config = {}) {
  const pageNum = Number(params.pageNum) > 0 ? Number(params.pageNum) : 1
  const pageSize = Number(params.pageSize) > 0 ? Number(params.pageSize) : 20
  return request.get(BASE, { ...config, params: { ...params, pageNum, pageSize } })
}

/**
 * 新建扫描任务。
 * 契约入参：{ taskName, target, scanType, options, autoReport } → data 为任务 ID
 */
export function createScanTask(payload) {
  return request.post(BASE, payload)
}

export function getScanTask(id, config = {}) {
  return request.get(`${BASE}/${id}`, config)
}

export function stopScanTask(id) {
  return request.post(`${BASE}/${id}/stop`)
}

export function deleteScanTask(id) {
  return request.delete(`${BASE}/${id}`)
}

/* ---------------- 爬虫结果（web_crawler 完成后由后端落库） ---------------- */

/**
 * 爬虫任务分页。扫描详情页用 scanTaskId 反查对应的 crawl_task.id。
 * 契约：{ code, data: { records, total, current, size } }，记录含 scanTaskId。
 */
export function listCrawlerTasks(params = {}, config = {}) {
  const pageNum = Number(params.pageNum) > 0 ? Number(params.pageNum) : 1
  const pageSize = Number(params.pageSize) > 0 ? Number(params.pageSize) : 50
  return request.get(`${CRAWLER_BASE}/tasks`, { ...config, params: { ...params, pageNum, pageSize } })
}

/** 爬取的页面：List<{ id, url, depth, status, contentType, contentLength, title }> */
export function getCrawlerPages(crawlTaskId, config = {}) {
  return request.get(`${CRAWLER_BASE}/tasks/${crawlTaskId}/pages`, config)
}

/** 爬虫发现：List<{ id, findingType, value, sourceUrl, riskLevel, extra }>；type 可选 API/JS/SENSITIVE。 */
export function getCrawlerFindings(crawlTaskId, type, config = {}) {
  return request.get(`${CRAWLER_BASE}/tasks/${crawlTaskId}/findings`, {
    ...config,
    params: type ? { type } : undefined
  })
}
