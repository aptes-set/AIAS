import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import OverviewView from '@/views/OverviewView.vue'

const { listTasksMock, pushMock } = vi.hoisted(() => ({
  listTasksMock: vi.fn(),
  pushMock: vi.fn()
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock })
}))

vi.mock('@/api/tasks', () => ({
  listTasks: (...args) => listTasksMock(...args)
}))

function task(id, state, extra = {}) {
  return {
    taskId: id,
    target: `https://${id}.test`,
    state,
    mode: 'auto',
    updatedAt: '2026-12-17T10:00:00',
    ...extra
  }
}

function mountOverview() {
  return mount(OverviewView, { global: { plugins: [ElementPlus] } })
}

beforeEach(() => {
  listTasksMock.mockReset()
  pushMock.mockReset()
})

describe('OverviewView 真实统计与状态', () => {
  it('loads every page and counts waiting_user and done separately from failed/stopped', async () => {
    const page1 = [
      task('waiting-user-1', 'waiting_user'),
      task('waiting-login-1', 'waiting_login'),
      task('running-1', 'running'),
      task('done-1', 'done', { finishedAt: '2026-12-17T09:00:00' }),
      task('failed-1', 'failed'),
      task('stopped-1', 'stopped'),
      ...Array.from({ length: 94 }, (_, index) => task(`created-${index}`, 'created'))
    ]
    const page2 = [
      task('waiting-user-2', 'waiting_user'),
      task('done-2', 'done', { finishedAt: '2026-12-17T11:00:00' }),
      task('done-3', 'done', { finishedAt: '2026-12-17T08:00:00' }),
      task('failed-2', 'failed'),
      task('running-2', 'running')
    ]
    listTasksMock.mockImplementation(async ({ page, size }) => {
      if (page === 1) return { code: 200, data: { items: page1, total: 105, page, size } }
      if (page === 2) return { code: 200, data: { items: page2, total: 105, page, size } }
      return { code: 200, data: { items: [], total: 105, page, size } }
    })

    const wrapper = mountOverview()
    await flushPromises()

    expect(listTasksMock).toHaveBeenNthCalledWith(1, { page: 1, size: 100 })
    expect(listTasksMock).toHaveBeenNthCalledWith(2, { page: 2, size: 100 })
    expect(wrapper.find('[data-test="summary-active"] .summary-value').text()).toBe('96')
    expect(wrapper.find('[data-test="summary-waiting-user"] .summary-value').text()).toBe('2')
    expect(wrapper.find('[data-test="summary-done"] .summary-value').text()).toBe('3')
    expect(wrapper.find('[data-test="summary-total"] .summary-value').text()).toBe('105')

    const doneRows = wrapper.findAll('[data-test="overview-done-row"]')
    expect(doneRows).toHaveLength(3)
    expect(doneRows.map((row) => row.text()).join('\n')).not.toContain('failed')
    expect(doneRows.map((row) => row.text()).join('\n')).not.toContain('stopped')
    expect(doneRows.map((row) => row.text()).join('\n')).toContain('done-1')
    expect(doneRows.map((row) => row.text()).join('\n')).toContain('done-2')
    expect(doneRows.map((row) => row.text()).join('\n')).toContain('done-3')
    expect(wrapper.find('[data-test="overview-waiting"]').text()).toContain('waiting-user-2')
    expect(wrapper.find('[data-test="overview-waiting"]').text()).toContain('waiting-user-1')
    expect(wrapper.text()).not.toContain('先处理需要你介入的任务')
    wrapper.unmount()
  })

  it('shows explicit error state with dashes and retry, never empty or zero summaries', async () => {
    listTasksMock.mockRejectedValueOnce(new Error('任务服务不可用'))
    const wrapper = mountOverview()
    await flushPromises()

    const error = wrapper.find('[data-test="overview-error"]')
    expect(error.exists()).toBe(true)
    expect(error.text()).toContain('任务服务不可用')
    expect(wrapper.find('[data-test="summary-active"] .summary-value').text()).toBe('—')
    expect(wrapper.find('[data-test="summary-waiting-user"] .summary-value').text()).toBe('—')
    expect(wrapper.find('[data-test="summary-done"] .summary-value').text()).toBe('—')
    expect(wrapper.find('[data-test="summary-total"] .summary-value').text()).toBe('—')
    expect(wrapper.find('[data-test="overview-active-empty"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="overview-done-empty"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('没有进行中的任务')
    expect(wrapper.text()).not.toContain('还没有已完成的任务')

    listTasksMock.mockResolvedValueOnce({
      code: 200,
      data: {
        items: [
          task('done-ok', 'done'),
          task('failed-ok', 'failed'),
          task('waiting-ok', 'waiting_user')
        ],
        total: 3,
        page: 1,
        size: 100
      }
    })
    await error.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="overview-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="summary-waiting-user"] .summary-value').text()).toBe('1')
    expect(wrapper.find('[data-test="summary-done"] .summary-value').text()).toBe('1')
    expect(wrapper.find('[data-test="summary-total"] .summary-value').text()).toBe('3')
    expect(wrapper.findAll('[data-test="overview-done-row"]')).toHaveLength(1)
    wrapper.unmount()
  })

  it('shows loading placeholders before the first page resolves', async () => {
    let resolveList
    listTasksMock.mockImplementation(() => new Promise((resolve) => { resolveList = resolve }))
    const wrapper = mountOverview()
    await flushPromises()
    expect(wrapper.find('[data-test="overview-loading"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="summary-total"] .summary-value').text()).toBe('…')
    resolveList({ code: 200, data: { items: [], total: 0, page: 1, size: 100 } })
    await flushPromises()
    expect(wrapper.find('[data-test="overview-active-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="overview-done-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="summary-total"] .summary-value').text()).toBe('0')
    wrapper.unmount()
  })
})
