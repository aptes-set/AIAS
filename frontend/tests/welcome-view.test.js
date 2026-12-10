/**
 * B1-5.4 / 欢迎页（/welcome）：新增四段内容必须真的在页面上，且不出现占位文案。
 *
 * 断言口径（A1-13 ~ A1-16）：
 *   - 流程 4 步（授权 → 建任务 → 推理与证据 → 出报告），每步一句"用户看到什么"；
 *   - 能力清单 6–8 项真实能力名，每项带一句边界说明；
 *   - 边界与授权声明：仅授权目标 / 不做真实内网隧道 / 报告未完成标 incomplete；
 *   - 部署与访问：一台内网机器 / 同内网浏览器访问 / 不对公网开放 / BYOK；
 *   - 页脚版本号来自 package.json，页面里不出现 TODO / lorem / 示例文案。
 */
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import WelcomeView from '@/views/WelcomeView.vue'
import pkg from '../package.json'

const CAPABILITIES = ['SQL 注入', 'XSS', 'SSRF', '越权 / IDOR', '业务逻辑', '源码审计', '占位符链', 'flag 探测']

function mountWelcome() {
  return mount(WelcomeView, {
    global: {
      stubs: {
        RouterLink: { template: '<a><slot /></a>' }
      }
    }
  })
}

describe('WelcomeView 内容充实（B1-5.4）', () => {
  it('四段内容 section 都在：流程 / 能力 / 边界与授权 / 部署与访问（A1-13 ~ A1-15）', () => {
    const wrapper = mountWelcome()

    for (const selector of ['#flow', '#capabilities', '#boundaries', '#deploy']) {
      expect(wrapper.find(selector).exists()).toBe(true)
    }

    // 流程 4 步，每步都有一句"你看到：…"
    const steps = wrapper.find('#flow').findAll('li')
    expect(steps).toHaveLength(4)
    for (const step of steps) {
      expect(step.text()).toContain('你看到')
    }
    expect(wrapper.find('#flow').text()).toContain('授权')
    expect(wrapper.find('#flow').text()).toContain('出报告')

    // 能力清单：6–8 项，真实能力名 + 每项一句边界说明
    const cards = wrapper.find('#capabilities').findAll('.welcome-card')
    expect(cards.length).toBeGreaterThanOrEqual(6)
    expect(cards.length).toBeLessThanOrEqual(8)
    const capabilityText = wrapper.find('#capabilities').text()
    for (const name of CAPABILITIES) {
      expect(capabilityText).toContain(name)
    }
    for (const card of cards) {
      expect(card.find('p').text().length).toBeGreaterThan(8)
    }

    // 边界与授权 / 部署与访问的硬句子
    const boundaries = wrapper.find('#boundaries').text()
    expect(boundaries).toContain('只对授权目标动作')
    expect(boundaries).toContain('不做真实内网隧道')
    expect(boundaries).toContain('incomplete')

    const deploy = wrapper.find('#deploy').text()
    expect(deploy).toContain('一台内网机器')
    expect(deploy).toContain('同内网浏览器访问')
    expect(deploy).toContain('不对公网开放')
    expect(deploy).toContain('BYOK')

    wrapper.unmount()
  })

  it('页脚版本号取自 package.json，且页面无占位文案（A1-16）', () => {
    const wrapper = mountWelcome()

    const version = wrapper.find('[data-test="welcome-version"]')
    expect(version.exists()).toBe(true)
    expect(version.text()).toContain(pkg.version)

    const html = wrapper.html()
    expect(html).not.toMatch(/TODO/i)
    expect(html).not.toMatch(/lorem/i)
    expect(html).not.toContain('示例文案')

    wrapper.unmount()
  })
})
