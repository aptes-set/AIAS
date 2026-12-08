import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import TasksView from '@/views/TasksView.vue'
import { createTaskEventStream } from '@/utils/taskStream'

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
  return { taskId: id, target, state, mode: 'auto', updatedAt: '2026-01-01T00:00:00' }
}

function mountTasks() {
  return mount(TasksView, { global: { plugins: [ElementPlus] } })
}

function sseResponse(chunks) {
  const encoder = new TextEncoder()
  return {
    ok: true,
    status: 200,
    body: new ReadableStream({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(encoder.encode(chunk))
        controller.close()
      }
    })
  }
}

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

beforeEach(() => {
  listTasksMock.mockReset()
  createTaskMock.mockReset()
  pushMock.mockReset()
  sessionStorage.clear()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('TasksView 分页与状态', () => {
  it('renders paged tasks, total count and page size controls', async () => {
    listTasksMock.mockResolvedValue({
      code: 200,
      data: { items: [task('t1', 'https://a.test'), task('t2', 'https://b.test')], total: 42, page: 2, size: 20 }
    })
    const wrapper = mountTasks()
    await flushPromises()

    expect(listTasksMock).toHaveBeenCalledWith({ page: 1, size: 20 })
    expect(wrapper.findAll('[data-test="task-row"]')).toHaveLength(2)
    expect(wrapper.find('[data-test="pagination"]').text()).toContain('共 42 个任务')
    expect(wrapper.text()).toContain('https://a.test')
    expect(wrapper.find('[data-test="task-error"]').exists()).toBe(false)
  })

  it('requests the next page from the pager', async () => {
    listTasksMock.mockResolvedValue({
      code: 200,
      data: { items: [task('t1', 'https://a.test')], total: 42, page: 1, size: 20 }
    })
    const wrapper = mountTasks()
    await flushPromises()

    const next = wrapper.find('.btn-next')
    expect(next.exists()).toBe(true)
    await next.trigger('click')
    await flushPromises()

    expect(listTasksMock).toHaveBeenLastCalledWith({ page: 2, size: 20 })
  })

  it('shows the empty state with a create call to action', async () => {
    listTasksMock.mockResolvedValue({ code: 200, data: { items: [], total: 0, page: 1, size: 20 } })
    const wrapper = mountTasks()
    await flushPromises()

    const empty = wrapper.find('[data-test="empty-state"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('还没有任务，去创建一个')
    expect(wrapper.find('[data-test="task-list"]').exists()).toBe(false)
  })

  it('shows an error state and retries successfully', async () => {
    listTasksMock.mockRejectedValueOnce(new Error('后端不可用'))
    const wrapper = mountTasks()
    await flushPromises()

    expect(wrapper.find('[data-test="task-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="task-error"]').text()).toContain('后端不可用')

    listTasksMock.mockResolvedValueOnce({
      code: 200,
      data: { items: [task('t9', 'https://retry.test')], total: 1, page: 1, size: 20 }
    })
    await wrapper.find('[data-test="retry"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="task-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="task-row"]')).toHaveLength(1)
    expect(wrapper.text()).toContain('https://retry.test')
  })

  it('restores the previous scroll position when returning to the list', async () => {
    listTasksMock.mockResolvedValue({ code: 200, data: { items: [], total: 0, page: 1, size: 20 } })
    sessionStorage.setItem('aias:tasks:restore-scroll', '1')
    sessionStorage.setItem('aias:tasks:scroll', '480')
    const scrollTo = vi.spyOn(window, 'scrollTo').mockImplementation(() => {})

    mountTasks()
    await flushPromises()
    await nextTick()

    expect(scrollTo).toHaveBeenCalledWith({ top: 480 })
    scrollTo.mockRestore()
  })
})

describe('task event stream (SSE)', () => {
  it('stops reconnecting after the terminal done frame', async () => {
    const fetchImpl = vi.fn().mockResolvedValue(
      sseResponse([
        'id: 1\nevent: thinking\ndata: {"seq":1,"type":"thinking","payload":"{\\"text\\":\\"推理\\"}","createdAt":"2026-01-01T00:00:00"}\n\n',
        'data: {"type":"done","state":"done"}\n\n'
      ])
    )
    const events = []
    const done = vi.fn()
    const stream = createTaskEventStream({
      taskId: 't1',
      fetchImpl,
      onEvent: (event) => events.push(event),
      onDone: done
    })

    stream.start()
    await wait(40)

    expect(fetchImpl).toHaveBeenCalledTimes(1)
    expect(events).toHaveLength(1)
    expect(events[0].type).toBe('thinking')
    expect(done).toHaveBeenCalledWith('done')
    expect(stream.finished).toBe(true)

    await wait(220)
    expect(fetchImpl).toHaveBeenCalledTimes(1)
    stream.stop()
  })

  it('reconnects with Last-Event-ID after an interrupted stream', async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce(
        sseResponse([
          'id: 5\nevent: action\ndata: {"seq":5,"type":"action","payload":"{}","createdAt":"2026-01-01T00:00:00"}\n\n'
        ])
      )
      .mockResolvedValueOnce(sseResponse(['data: {"type":"done","state":"done"}\n\n']))

    const done = vi.fn()
    const stream = createTaskEventStream({
      taskId: 't1',
      fetchImpl,
      setTimeoutImpl: (fn) => {
        fn()
        return 1
      },
      clearTimeoutImpl: () => {},
      onDone: done
    })

    stream.start()
    await wait(60)

    expect(fetchImpl).toHaveBeenCalledTimes(2)
    expect(fetchImpl.mock.calls[1][1].headers['Last-Event-ID']).toBe('5')
    expect(done).toHaveBeenCalledWith('done')
  })
})
