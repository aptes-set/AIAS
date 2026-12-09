import request from '@/utils/request'

const BASE = '/monitor'

/**
 * 运行状态总览。
 * 契约：{
 *   engine: { onlineCount, avgCpuPercent, avgMemoryPercent, activeTasks, totalCapacity },
 *   queue:  { taskQueueDepth, resultQueueDepth, deadLetterQueueDepth, available },
 *   redis:  { available, checkpointKeyCount, idempotentKeyCount },
 *   jvm:    { heapUsedMb, heapMaxMb, heapUsagePercent, uptimeSeconds, javaVersion }
 * }
 * 页面按 10s 轮询，这里默认 silent：错误由页面 inline-error 呈现，避免轮询刷屏。
 */
export function getMonitorOverview(config = {}) {
  return request.get(`${BASE}/overview`, { silent: true, ...config })
}

/**
 * 在线引擎明细。
 * 契约：List<{ engineId, cpuPercent, memoryPercent, activeTasks, maxWorkers, timestamp }>
 * timestamp 为 epoch 秒，只保留 30 秒内的心跳。
 */
export function getMonitorEngines(config = {}) {
  return request.get(`${BASE}/engines`, { silent: true, ...config })
}

/**
 * 队列明细。
 * 契约：{
 *   available, timestamp,
 *   queues: [{ name, messages, consumers, ok }],
 *   taskStats: { PENDING, RUNNING, SUCCESS, FAILED, STOPPED },
 *   running: [{ id, taskName, target, progress, updateTime, userId }],
 *   recentFailed: [{ id, taskName, target, updateTime }]
 * }
 */
export function getMonitorQueue(config = {}) {
  return request.get(`${BASE}/queue`, { silent: true, ...config })
}
