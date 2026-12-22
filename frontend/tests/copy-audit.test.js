import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const SRC = resolve(process.cwd(), 'src')

function sourceFiles(dir) {
  const out = []
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) out.push(...sourceFiles(full))
    else if (/\.(vue|js)$/.test(name)) out.push(full)
  }
  return out
}

const banned = [
  '不伪造',
  '不会伪造',
  '不把思考过程',
  '伪装成最终结论',
  '只回答三个问题',
  '石墨层级',
  '不纯黑霓虹',
  '全部按真人处理',
  '按真人方式处理',
  '指标墙',
  '把安全工作整理成可以复现的任务',
  'AI 可能会',
  '不会硬猜',
  '真实 provider 的有效性由后端在任务执行时校验',
  '绝不伪造'
]

describe('前端文案巡检', () => {
  it('contains none of the audited AI-flavored or self-certifying phrases', () => {
    const hits = []
    for (const file of sourceFiles(SRC)) {
      const text = readFileSync(file, 'utf8')
      for (const phrase of banned) {
        if (text.includes(phrase)) hits.push(`${file}: ${phrase}`)
      }
    }
    expect(hits).toEqual([])
  })

  it('keeps objective task copy for placeholders, settings, scan submission and authorization warning', () => {
    const read = (rel) => readFileSync(resolve(SRC, rel), 'utf8')
    expect(read('views/TaskDetailView.vue')).toContain('placeholder="补充说明或提示"')
    expect(read('views/TaskDetailView.vue')).toContain('授权凭证或目标信息未填写完整')
    expect(read('views/SettingsView.vue')).toContain('选择浅色、深色或跟随系统。')
    expect(read('views/AiScanView.vue')).not.toContain('已提交，等待执行')
    expect(read('views/AssetsView.vue')).not.toContain('详情接口暂未接入')
    expect(read('views/SettingsView.vue')).not.toContain('AIAS 8.0')
    expect(read('components/AppShell.vue')).not.toContain('AIAS 8.0')
    expect(read('views/LoginView.vue')).not.toContain('· 8.0')
    expect(read('views/MonitorView.vue')).toContain('FINISHED')
    expect(read('views/MonitorView.vue')).toContain('WAITING')
  })
})
