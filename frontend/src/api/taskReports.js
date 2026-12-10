/**
 * AI 任务报告（task_report）前端接口。
 *
 * 与扫描报告（scan_report，见 api/scan.js + /reports）是两条独立数据线：
 *   - 扫描报告：/api/reports，HTML 正文，页面内手工生成；
 *   - AI 任务报告：/api/v1/task-reports，markdown 正文，任务 finalize 时后端自动生成。
 *
 * 后端契约（2026-12-11 B1）：
 *   GET /api/v1/task-reports?page=1&size=20&keyword=
 *        → {code:200, data:{items:[{reportId,taskId,kind,createdAt,finalReason,targetUrl,title}], total, page, size}}
 *   GET /api/v1/task-reports/{reportId}/content  → 纯 markdown 文本
 *   GET /api/v1/task-reports/{reportId}/download → markdown 文件（blob）
 *   GET /api/v1/task-reports/{reportId}/pdf      → PDF（blob）；响应头 X-Aias-Pdf-Mode: degraded 表示 AI 不可用降级生成
 */
import axios from 'axios'
import request from '@/utils/request'
import { getAccessToken } from '@/utils/auth'

const BASE = '/v1/task-reports'

/**
 * 报告列表（分页 + 关键词）。
 * 返回统一 Result 包装（拦截器已解过一层）：{ code, data:{items,total,page,size} }
 */
export function list({ page = 1, size = 20, keyword = '' } = {}, config = {}) {
  const p = Number(page) > 0 ? Number(page) : 1
  const s = Number(size) > 0 ? Number(size) : 20
  return request.get(BASE, {
    ...config,
    params: { page: p, size: s, keyword: keyword || '' }
  })
}

/** 报告正文：纯 markdown 文本（拦截器对非 Result 响应原样返回字符串）。 */
export function content(reportId, config = {}) {
  return request.get(`${BASE}/${reportId}/content`, {
    responseType: 'text',
    silent: true,
    ...config
  })
}

/** 下载 markdown 文件（blob）。 */
export function download(reportId, config = {}) {
  return request.get(`${BASE}/${reportId}/download`, {
    responseType: 'blob',
    silent: true,
    timeout: 60000,
    ...config
  })
}

/**
 * 导出 PDF（blob）+ 降级标记。
 *
 * 这里不走 utils/request 的拦截器：拦截器只把 response.data 交回来，响应头会丢，
 * 而「是否 degraded」只能从 X-Aias-Pdf-Mode 读。所以用同一个 baseURL('/api') 和
 * 同一个 Bearer token 自己发一次，返回值固定为 { blob, degraded }。
 */
export async function pdf(reportId, config = {}) {
  const token = getAccessToken()
  const response = await axios.get(`/api${BASE}/${reportId}/pdf`, {
    responseType: 'blob',
    timeout: 60000,
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    ...config
  })
  return {
    blob: response.data,
    degraded: readPdfMode(response.headers)
  }
}

/** axios 会把响应头 key 统一小写；两种写法都兜一层，避免大小写踩空。 */
export function readPdfMode(headers) {
  const raw = headers?.['x-aias-pdf-mode'] ?? headers?.['X-Aias-Pdf-Mode'] ?? ''
  return String(raw).trim().toLowerCase() === 'degraded'
}
