import { describe, expect, it } from 'vitest'
import router from '@/router'

/** 取最后一段匹配记录的懒加载 source，用来确认路由落到了哪个页面组件。 */
function componentSource(path) {
  const resolved = router.resolve(path)
  const record = resolved.matched[resolved.matched.length - 1]
  const loader = record?.components?.default
  return typeof loader === 'function' ? loader.toString() : ''
}

describe('v8 路由表（扫描/系统六页）', () => {
  it('resolves the restored pages to their real views', () => {
    const cases = [
      ['/scans', 'ScanTasksView.vue', '扫描任务'],
      ['/scans/new', 'ScanNewView.vue', '新建扫描'],
      ['/scans/7', 'ScanDetailView.vue', '扫描详情'],
      ['/vulns', 'VulnsView.vue', '漏洞'],
      ['/monitor', 'MonitorView.vue', '运行状态'],
      ['/admin/logs', 'LogsView.vue', '操作日志'],
      ['/settings/ai', 'AiSettingsView.vue', 'AI 设置'],
      ['/reports', 'ReportsView.vue', '报告']
    ]

    for (const [path, view, title] of cases) {
      const resolved = router.resolve(path)
      expect(componentSource(path)).toContain(view)
      expect(resolved.meta?.title).toBe(title)
    }
  })

  it('keeps the remaining 7.0 redirects', () => {
    expect(router.resolve('/queue').matched[0].redirect).toBe('/settings')
    expect(router.resolve('/ai-settings').matched[0].redirect).toBe('/settings/ai')
    expect(router.resolve('/admin/users').matched[0].redirect).toBe('/settings')
    expect(router.resolve('/dashboard').matched[0].redirect).toBe('/')
  })
})
