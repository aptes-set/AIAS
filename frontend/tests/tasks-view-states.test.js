/**
 * B0-1 / N-28②：任务页的错态与空态必须互斥。
 *
 * 判定口径（对应验收 A0-2）：
 *   - 接口拒绝 → 页面只有错误横幅（data-test="task-error"）+ 重试按钮，
 *     不允许同时渲染 [data-test="empty-state"] 或 [data-test="task-list"]；
 *   - 成功但总数 0 → 只有空态（data-test="empty-state"），没有错误横幅；
 *   - 成功且有数据 → 只有列表，空态与错态都不出现。
 *
 * 互斥是 v-if / v-else-if 链实现的（不是 CSS 隐藏），所以这里直接断言 DOM 里没有那个块。
 */
import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import TasksView from '@/views/TasksView.vue'

const { listTasksMock, createTaskMock, pushMock } = vi.hoisted(() => ({
  listTasksMock: vi.fn(),
  createTaskMock: vi.fn(),
  pushMock: vi.fn()
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {}, params: {} }),
  useRouter: () => ({ push: pushMock })
}))

vi.mock('@/api/tasks', () => ({
  listTasks: (...args) => listTasksMock(...args),
  createTask: (...args) => createTaskMock(...args)
}))

function task(id, target, state = 'running') {
  return { taskId: id, target, state, mode: 'auto', updatedAt: '2026-12-11T00:00:00' }
}

function mountTasks() {
  return mount(TasksView, { global: { plugins: [ElementPlus] }, attachTo: document.body })
}

beforeEach(() => {
  listTasksMock.mockReset()
  createTaskMock.mockReset()
  pushMock.mockReset()
  document.body.innerHTML = ''
  try {
    sessionStorage.clear()
  } catch {
    /* 存储不可用时忽略 */
  }
})

describe('TasksView 错态与空态互斥（B0-1 / N-28②）', () => {
  it('接口报错时只有错误横幅 + 重试，不出现空态与列表', async () => {
    listTasksMock.mockRejectedValue(new Error('任务服务不可用'))

    const wrapper = mountTasks()
    await flushPromises()

    const errorBox = wrapper.find('[data-test="task-error"]')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.text()).toContain('任务服务不可用')
    expect(wrapper.find('[data-test="retry"]').exists()).toBe(true)

    // 关键断言：错态时 DOM 里不存在空态块，也不存在列表
    expect(wrapper.find('[data-test="empty-state"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="task-list"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('还没有任务')

    wrapper.unmount()
  })

  it('成功但 total=0 时只有空态，没有错误横幅与列表', async () => {
    listTasksMock.mockResolvedValue({ code: 200, data: { items: [], total: 0, page: 1, size: 20 } })

    const wrapper = mountTasks()
    await flushPromises()

    const empty = wrapper.find('[data-test="empty-state"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('还没有任务，去创建一个')

    expect(wrapper.find('[data-test="task-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="task-list"]').exists()).toBe(false)

    wrapper.unmount()
  })

  it('成功且有数据时只出列表，空态与错态都不渲染', async () => {
    listTasksMock.mockResolvedValue({
      code: 200,
      data: { items: [task('t1', 'https://a.test', 'done')], total: 1, page: 1, size: 20 }
    })

    const wrapper = mountTasks()
    await flushPromises()

    expect(wrapper.find('[data-test="task-list"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-test="task-row"]')).toHaveLength(1)
    expect(wrapper.find('[data-test="empty-state"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="task-error"]').exists()).toBe(false)

    wrapper.unmount()
  })

  it('错态点重试后恢复列表，错误横幅随之消失', async () => {
    listTasksMock.mockRejectedValueOnce(new Error('任务加载失败，请检查后端服务。'))

    const wrapper = mountTasks()
    await flushPromises()
    expect(wrapper.find('[data-test="task-error"]').exists()).toBe(true)

    listTasksMock.mockResolvedValueOnce({
      code: 200,
      data: { items: [task('t2', 'https://retry.test', 'done')], total: 1, page: 1, size: 20 }
    })
    await wrapper.find('[data-test="retry"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="task-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="task-list"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('https://retry.test')

    wrapper.unmount()
  })
})
