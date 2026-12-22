import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import ScanDetailView from '@/views/ScanDetailView.vue'

const { api, vulnApi } = vi.hoisted(() => ({
  api: {
    detail: vi.fn(),
    crawlerTasks: vi.fn(),
    crawlerPages: vi.fn(),
    crawlerFindings: vi.fn()
  },
  vulnApi: { importFromScan: vi.fn() }
}))

vi.mock('@/router', () => ({ default: { push: vi.fn(), replace: vi.fn() } }))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '7' }, query: {} }),
  useRouter: () => ({ push: vi.fn() })
}))

vi.mock('@/api/scan', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    getScanTask: (...args) => api.detail(...args),
    stopScanTask: vi.fn(),
    listCrawlerTasks: (...args) => api.crawlerTasks(...args),
    getCrawlerPages: (...args) => api.crawlerPages(...args),
    getCrawlerFindings: (...args) => api.crawlerFindings(...args)
  }
})

vi.mock('@/api/vuln', async (importOriginal) => {
  const actual = await importOriginal()
  return { ...actual, importVulnsFromScan: (...args) => vulnApi.importFromScan(...args) }
})

function httpHeaderTask(status = 'FINISHED') {
  return {
    code: 200,
    data: {
      id: 7,
      taskName: '门户安全头核查',
      target: 'https://portal.test',
      scanType: 'http_header',
      status,
      progress: status === 'FINISHED' ? 100 : 40,
      createTime: '2026-12-09T10:00:00',
      updateTime: '2026-12-09T10:05:00',
      resultJson: JSON.stringify({
        score: 80,
        total_headers: 15,
        findings: [
          {
            header: 'Content-Security-Policy',
            status: 'missing',
            description: '防止 XSS',
            recommendation: '添加 CSP'
          },
          { header: 'X-Frame-Options', status: 'valid', value: 'DENY', description: '防止点击劫持' }
        ]
      })
    }
  }
}

function mountDetail() {
  return mount(ScanDetailView, { global: { plugins: [ElementPlus] }, attachTo: document.body })
}

beforeEach(() => {
  Object.values(api).forEach((mock) => mock.mockReset())
  vulnApi.importFromScan.mockReset()
  api.crawlerTasks.mockResolvedValue({ code: 200, data: { records: [], total: 0 } })
  api.crawlerPages.mockResolvedValue({ code: 200, data: [] })
  api.crawlerFindings.mockResolvedValue({ code: 200, data: [] })
  document.body.innerHTML = ''
})

describe('ScanDetailView 扫描详情', () => {
  it('renders the finished task with findings and imports vulnerabilities', async () => {
    api.detail.mockResolvedValue(httpHeaderTask('FINISHED'))
    vulnApi.importFromScan.mockResolvedValue({
      code: 200,
      data: { imported: 2, skipped: 1, taskId: 7 }
    })

    const wrapper = mountDetail()
    await flushPromises()

    expect(wrapper.find('[data-test="scan-title"]').text()).toBe('门户安全头核查')
    expect(wrapper.text()).toContain('已完成')
    // findings tab 列出缺失项
    expect(wrapper.text()).toContain('Content-Security-Policy')
    // 类型专属 tab 标题与缺失状态
    expect(wrapper.text()).toContain('安全头')
    expect(wrapper.text()).toContain('缺失')

    await wrapper.find('[data-test="import-vulns"]').trigger('click')
    await flushPromises()

    expect(vulnApi.importFromScan).toHaveBeenCalledWith('7')
    const summary = wrapper.find('[data-test="import-result"]')
    expect(summary.exists()).toBe(true)
    expect(summary.text()).toContain('新增 2 条')
    expect(summary.text()).toContain('跳过 1 条')

    wrapper.unmount()
  })

  it('shows the empty findings state for a running task without results', async () => {
    api.detail.mockResolvedValue({
      code: 200,
      data: {
        id: 7,
        taskName: '进行中的任务',
        target: 'https://running.test',
        scanType: 'port_scan',
        status: 'RUNNING',
        progress: 30,
        resultJson: null
      }
    })

    const wrapper = mountDetail()
    await flushPromises()

    expect(wrapper.text()).toContain('执行中')
    expect(wrapper.find('[data-test="findings-empty"]').exists()).toBe(true)
    const importButton = wrapper.find('[data-test="import-vulns"]')
    expect(importButton.attributes('disabled')).toBeDefined()

    wrapper.unmount()
  })

  it('falls back to an empty crawler tab when there is no crawl result', async () => {
    api.detail.mockResolvedValue(httpHeaderTask('FINISHED'))

    const wrapper = mountDetail()
    await flushPromises()

    const crawlerTab = wrapper.findAll('.el-tabs__item').find((item) => item.text() === '爬虫')
    expect(crawlerTab).toBeTruthy()
    await crawlerTab.trigger('click')
    await flushPromises()

    expect(api.crawlerTasks).toHaveBeenCalled()
    const empty = wrapper.find('[data-test="crawler-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('还没有爬虫结果')

    wrapper.unmount()
  })

  it('shows unknown severity as 未知 and keeps found_files/found_paths out of vulnerability findings', async () => {
    api.detail.mockResolvedValue({
      code: 200,
      data: {
        id: 7,
        taskName: '敏感文件扫描',
        target: 'https://portal.test',
        scanType: 'sensitive_file',
        status: 'FINISHED',
        progress: 100,
        resultJson: JSON.stringify({
          findings: [{ name: '未定级的发现项', description: '需要人工确认等级' }],
          found_files: [{ path: '/.env', url: 'https://portal.test/.env', size: 128 }],
          found_paths: [{ path: '/admin', status_code: 200, title: '后台入口' }]
        })
      }
    })

    const wrapper = mountDetail()
    await flushPromises()

    const findingsPane = wrapper.findAll('.el-tab-pane')[0]
    const level = findingsPane.find('.level')
    expect(level.exists()).toBe(true)
    expect(level.text()).toBe('未知')
    expect(findingsPane.text()).toContain('未定级的发现项')
    expect(findingsPane.text()).not.toContain('中危')
    expect(findingsPane.text()).not.toContain('低危')
    expect(findingsPane.text()).not.toContain('敏感文件可达')
    expect(findingsPane.text()).not.toContain('可访问路径: /admin')
    expect(findingsPane.text()).not.toContain('/.env')

    const typedTab = wrapper.findAll('.el-tabs__item').find((item) => item.text() === '敏感文件')
    expect(typedTab).toBeTruthy()
    await typedTab.trigger('click')
    await flushPromises()
    const typedPane = wrapper.findAll('.el-tab-pane')[1]
    expect(typedPane.text()).toContain('命中文件')
    expect(typedPane.text()).toContain('/.env')
    expect(typedPane.text()).toContain('https://portal.test/.env')
    wrapper.unmount()
  })

  it('shows an explicit error with retry and no empty findings state when the detail API fails', async () => {
    api.detail.mockRejectedValueOnce(new Error('扫描详情不可用'))
    const wrapper = mountDetail()
    await flushPromises()

    const error = wrapper.find('[data-test="scan-detail-error"]')
    expect(error.exists()).toBe(true)
    expect(error.text()).toContain('扫描详情不可用')
    expect(error.find('button').exists()).toBe(true)
    expect(wrapper.find('[data-test="findings-empty"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('还没有发现')

    api.detail.mockResolvedValueOnce(httpHeaderTask('FINISHED'))
    await error.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="scan-detail-error"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('Content-Security-Policy')
    wrapper.unmount()
  })
})
