import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import AssetsView from '@/views/AssetsView.vue'

const { requestMock } = vi.hoisted(() => ({
  requestMock: { get: vi.fn(), post: vi.fn() }
}))

vi.mock('@/utils/request', () => ({ default: requestMock }))

function mountAssets() {
  return mount(AssetsView, { global: { plugins: [ElementPlus] }, attachTo: document.body })
}

async function openFirstRow(wrapper) {
  await flushPromises()
  const row = wrapper.find('.el-table__body .el-table__row')
  expect(row.exists()).toBe(true)
  await row.trigger('click')
  await flushPromises()
}

beforeEach(() => {
  requestMock.get.mockReset()
  requestMock.post.mockReset()
  document.body.innerHTML = ''
})

describe('AssetsView 资产详情', () => {
  it('点击行用列表行数据展示全部真实字段，不再提示详情接口未接入', async () => {
    const row = {
      id: 17,
      assetName: '官网',
      target: 'https://www.example.com',
      assetType: 'DOMAIN',
      groupId: 9,
      owner: '张三',
      status: 1,
      companyId: 3,
      companySource: 'explicit',
      userId: 42,
      deleted: 0,
      createTime: '2026-12-17T09:30:00',
      updateTime: '2026-12-17T10:45:00',
      extraNote: '业务系统'
    }
    requestMock.get.mockResolvedValue({ code: 200, data: { records: [row], total: 1 } })

    const wrapper = mountAssets()
    await openFirstRow(wrapper)

    const drawer = wrapper.find('[data-test="asset-detail"]')
    expect(drawer.exists()).toBe(true)
    expect(drawer.text()).toContain('资产详情')
    expect(drawer.text()).toContain('官网')
    expect(drawer.text()).not.toContain('详情接口暂未接入')

    const expected = {
      id: '17',
      assetName: '官网',
      target: 'https://www.example.com',
      assetType: 'DOMAIN',
      groupId: '9',
      owner: '张三',
      status: '启用',
      companyId: '3',
      companySource: 'explicit',
      userId: '42',
      deleted: '0',
      createTime: '2026-12-17T09:30:00',
      updateTime: '2026-12-17T10:45:00',
      extraNote: '业务系统'
    }
    for (const [key, value] of Object.entries(expected)) {
      const field = drawer.find(`[data-test="asset-detail-${key}"]`)
      expect(field.exists(), `missing field ${key}`).toBe(true)
      expect(field.text()).toContain(value)
    }

    // 列表行没有 groupName，详情不补造该字段。
    expect(drawer.find('[data-test="asset-detail-groupName"]').exists()).toBe(false)
    expect(wrapper.find('.el-table__header').text()).toContain('分组')
    const cells = wrapper.findAll('.el-table__body .el-table__row td')
    expect(cells[1].text()).toBe('DOMAIN')
    expect(cells[2].text()).toBe('9')
    expect(cells[4].text()).toContain('启用')

    await wrapper.find('[data-test="asset-detail-close"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="asset-detail"]').exists()).toBe(false)

    wrapper.unmount()
  })

  it('行里缺失的字段不显示占位假数据，只展示实际返回的字段', async () => {
    requestMock.get.mockResolvedValue({
      code: 200,
      data: { records: [{ id: 2, assetName: '最小资产', status: 0 }], total: 1 }
    })

    const wrapper = mountAssets()
    await openFirstRow(wrapper)

    const drawer = wrapper.find('[data-test="asset-detail"]')
    expect(drawer.exists()).toBe(true)
    expect(drawer.find('[data-test="asset-detail-id"]').text()).toContain('2')
    expect(drawer.find('[data-test="asset-detail-assetName"]').text()).toContain('最小资产')
    expect(drawer.find('[data-test="asset-detail-status"]').text()).toContain('停用')
    expect(drawer.find('[data-test="asset-detail-groupId"]').exists()).toBe(false)
    expect(drawer.find('[data-test="asset-detail-companyId"]').exists()).toBe(false)
    expect(drawer.find('[data-test="asset-detail-owner"]').exists()).toBe(false)
    expect(drawer.text()).not.toContain('undefined')
    expect(drawer.text()).not.toContain('null')

    wrapper.unmount()
  })
})
