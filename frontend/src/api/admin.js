import request from '@/utils/request'

const BASE = '/admin/logs'

/**
 * 操作日志分页（需要 log:list 权限）。
 * 契约：{ code, data: { records, total, current, size } }
 * 查询条件：username / path / method / startTime / endTime（yyyy-MM-dd HH:mm:ss）
 */
export function listLogs(params = {}, config = {}) {
  const pageNum = Number(params.pageNum) > 0 ? Number(params.pageNum) : 1
  const pageSize = Number(params.pageSize) > 0 ? Number(params.pageSize) : 20
  return request.get(BASE, { ...config, params: { ...params, pageNum, pageSize } })
}

/** 单条日志详情（需要 log:detail 权限）。 */
export function getLogDetail(id, config = {}) {
  return request.get(`${BASE}/${id}`, config)
}
