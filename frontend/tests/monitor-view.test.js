import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import MonitorView from '@/views/MonitorView.vue'

const { api, pushMock } = vi.hoisted(() => ({
  api: { overview: vi.fn(), engines: vi.fn(), queue: vi.fn() },
  pushMock: vi.fn()
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock })
}))

vi.mock('@/api/monitor', () => ({
  getMonitorOverview: (...args) => api.overview(...args),
  getMonitorEngines: (...args) => api.engines(...args),
  getMonitorQueue: (...args) => api.queue(...args)
}))

function mountMonitor() {
  return mount(MonitorView, { global: { plugins: [ElementPlus] } })
}

beforeEach(() => {
  api.overview.mockReset()
  api.engines.mockReset()
  api.queue.mockReset()
  pushMock.mockReset()
})

describe('MonitorView 运行状态', () => {
  it('renders engine cards with cpu, memory, active tasks and heartbeat', async () => {
    api.overview.mockResolvedValue({
      code: 200,
      data: {
        engine: { onlineCount: 1, avgCpuPercent: 12.5, avgMemoryPercent: 30, activeTasks: 2, totalCapacity: 5 },
        queue: { taskQueueDepth: 3, resultQueueDepth: 1, deadLetterQueueDepth: 0 }
      }
    })
    api.engines.mockResolvedValue({
      code: 200,
      data: [
        {
          engineId: 'abcdef1234567890',
          cpuPercent: 12.5,
          memoryPercent: 30,
          activeTasks: 2,
          maxWorkers: 5,
          timestamp: 1765000000
        }
      ]
    })
    api.queue.mockResolvedValue({
      code: 200,
      data: {
        queues: [{ name: 'scan_task_queue', messages: 3, consumers: 1, ok: true }],
        taskStats: { RUNNING: 1 },
        recentFailed: []
      }
    })

    const wrapper = mountMonitor()
    await flushPromises()

    const card = wrapper.find('[data-test="engine-card"]')
    expect(card.exists()).toBe(true)
    const text = card.text()
    expect(text).toContain('abcdef12')
    expect(text).toContain('13%')
    expect(text).toContain('2 / 5')
    expect(wrapper.text()).toContain('scan_task_queue')
    expect(wrapper.find('[data-test="failed-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="monitor-error"]').exists()).toBe(false)

    wrapper.unmount()
  })

  it('shows empty states when no engine and no failed task', async () => {
    api.overview.mockResolvedValue({ code: 200, data: {} })
    api.engines.mockResolvedValue({ code: 200, data: [] })
    api.queue.mockResolvedValue({ code: 200, data: { queues: [], taskStats: {}, recentFailed: [] } })

    const wrapper = mountMonitor()
    await flushPromises()

    const empty = wrapper.find('[data-test="engine-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('当前没有在线引擎')
    expect(wrapper.find('[data-test="failed-empty"]').exists()).toBe(true)

    wrapper.unmount()
  })

  it('shows an inline error when the monitor endpoints fail', async () => {
    api.overview.mockRejectedValue(new Error('监控不可用'))
    api.engines.mockRejectedValue(new Error('监控不可用'))
    api.queue.mockRejectedValue(new Error('监控不可用'))

    const wrapper = mountMonitor()
    await flushPromises()

    const error = wrapper.find('[data-test="monitor-error"]')
    expect(error.exists()).toBe(true)
    expect(error.text()).toContain('监控不可用')
    expect(wrapper.find('[data-test="stat-online"]').text()).toBe('—')
    expect(wrapper.find('[data-test="stat-queue"]').text()).toBe('—')
    expect(wrapper.find('[data-test="engine-empty"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="failed-empty"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('当前没有在线引擎')
    expect(wrapper.text()).not.toContain('没有失败任务')

    wrapper.unmount()
  })

  it('derives engine online state from heartbeat instead of a hardcoded online badge', async () => {
    const now = Math.floor(Date.now() / 1000)
    api.overview.mockResolvedValue({
      code: 200,
      data: {
        engine: { onlineCount: 2, avgCpuPercent: 10, avgMemoryPercent: 20, activeTasks: 1, totalCapacity: 4 },
        queue: { taskQueueDepth: 0, resultQueueDepth: 0, deadLetterQueueDepth: 0 }
      }
    })
    api.engines.mockResolvedValue({
      code: 200,
      data: [
        { engineId: 'fresh-engine', timestamp: now, cpuPercent: 1, memoryPercent: 2, activeTasks: 0, maxWorkers: 2 },
        { engineId: 'stale-engine', timestamp: now - 120, cpuPercent: 1, memoryPercent: 2, activeTasks: 0, maxWorkers: 2 },
        { engineId: 'unknown-engine', cpuPercent: 1, memoryPercent: 2, activeTasks: 0, maxWorkers: 2 }
      ]
    })
    api.queue.mockResolvedValue({
      code: 200,
      data: { queues: [], taskStats: {}, recentFailed: [] }
    })

    const wrapper = mountMonitor()
    await flushPromises()

    const statuses = wrapper.findAll('[data-test="engine-status"]').map((node) => node.text())
    expect(statuses).toEqual(['在线', '离线', '未知'])
    expect(statuses.filter((text) => text === '在线')).toHaveLength(1)
    wrapper.unmount()
  })

  it('reads actual WAITING/FINISHED task stats instead of showing zero for wait/done columns', async () => {
    api.overview.mockResolvedValue({
      code: 200,
      data: {
        engine: { onlineCount: 1, avgCpuPercent: 10, avgMemoryPercent: 20, activeTasks: 1, totalCapacity: 4 },
        queue: { taskQueueDepth: 0, resultQueueDepth: 0, deadLetterQueueDepth: 0 }
      }
    })
    api.engines.mockResolvedValue({ code: 200, data: [] })
    api.queue.mockResolvedValue({
      code: 200,
      data: {
        queues: [],
        taskStats: { WAITING: 4, RUNNING: 2, FINISHED: 7, FAILED: 1, STOPPED: 3 },
        recentFailed: []
      }
    })

    const wrapper = mountMonitor()
    await flushPromises()

    const chips = wrapper.findAll('[data-test="task-stat"]').map((node) => node.text().replace(/\s+/g, ''))
    expect(chips).toEqual(['等待4', '运行2', '完成7', '失败1', '停止3'])
    wrapper.unmount()
  })

  it('keeps compatibility with legacy PENDING/SUCCESS keys and prefers a non-zero alias', async () => {
    api.overview.mockResolvedValue({
      code: 200,
      data: {
        engine: { onlineCount: 1, avgCpuPercent: 10, avgMemoryPercent: 20, activeTasks: 1, totalCapacity: 4 },
        queue: { taskQueueDepth: 0, resultQueueDepth: 0, deadLetterQueueDepth: 0 }
      }
    })
    api.engines.mockResolvedValue({ code: 200, data: [] })
    api.queue.mockResolvedValue({
      code: 200,
      data: {
        queues: [],
        taskStats: { PENDING: 2, RUNNING: 1, SUCCESS: 5, FAILED: 0, STOPPED: 1 },
        recentFailed: []
      }
    })

    const legacy = mountMonitor()
    await flushPromises()
    expect(legacy.findAll('[data-test="task-stat"]').map((node) => node.text().replace(/\s+/g, '')))
      .toEqual(['等待2', '运行1', '完成5', '失败0', '停止1'])
    legacy.unmount()

    api.queue.mockResolvedValue({
      code: 200,
      data: {
        queues: [],
        taskStats: { PENDING: 0, WAITING: 6, SUCCESS: 0, FINISHED: 9, RUNNING: 1, FAILED: 0, STOPPED: 0 },
        recentFailed: []
      }
    })

    const mixed = mountMonitor()
    await flushPromises()
    const chips = mixed.findAll('[data-test="task-stat"]').map((node) => node.text().replace(/\s+/g, ''))
    expect(chips).toEqual(['等待6', '运行1', '完成9', '失败0', '停止0'])
    mixed.unmount()
  })
})
