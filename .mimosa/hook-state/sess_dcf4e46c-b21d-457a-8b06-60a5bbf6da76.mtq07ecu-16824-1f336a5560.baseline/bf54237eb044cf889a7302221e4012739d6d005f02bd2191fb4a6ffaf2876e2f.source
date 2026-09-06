import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

// mock axios 封装：AssetManagement.vue 通过 request.get/delete/put 调用后端
vi.mock('@/utils/request', () => ({
    default: {
        get: vi.fn(),
        post: vi.fn(),
        put: vi.fn(),
        delete: vi.fn()
    }
}))
// mock 权限 store：授予全部资产权限以便渲染操作按钮
vi.mock('@/store/user', () => ({
    useUserStore: () => ({
        hasPermission: (code) => ['asset:add', 'asset:edit', 'asset:delete'].includes(code)
    })
}))

import request from '@/utils/request'
import ElementPlus from 'element-plus'
import AssetManagement from '@/views/AssetManagement.vue'

const assetPageResponse = {
    code: 200,
    data: {
        records: [
            { id: 1, assetName: '官网', target: 'https://example.com', assetType: 'URL', groupId: null, owner: 'admin', status: 1 },
            { id: 2, assetName: 'API', target: 'https://api.example.com', assetType: 'URL', groupId: null, owner: 'admin', status: 0 }
        ],
        total: 2
    }
}

const groupListResponse = { code: 200, data: [{ id: 3, groupName: '生产环境', description: '', assetCount: 0 }] }

describe('AssetManagement.vue', () => {
    beforeEach(() => {
        vi.clearAllMocks()
        request.get.mockImplementation((url) => {
            if (url === '/assets') return Promise.resolve(assetPageResponse)
            if (url === '/asset-groups') return Promise.resolve(groupListResponse)
            return Promise.resolve({ code: 404, message: 'not found' })
        })
        // Element Plus 表单/弹窗在 jsdom 下的 ResizeObserver 等依赖
        global.ResizeObserver = global.ResizeObserver || class { observe() {} unobserve() {} disconnect() {} }
    })

    it('渲染资产列表并显示目标地址', async () => {
        const wrapper = mount(AssetManagement, {
            global: { plugins: [ElementPlus] }
        })
        await flushPromises()

        expect(request.get).toHaveBeenCalledWith('/assets', expect.objectContaining({ params: expect.anything() }))
        const rows = wrapper.findAll('.el-table__row')
        expect(rows.length).toBe(2)
        expect(wrapper.text()).toContain('https://example.com')
        expect(wrapper.text()).toContain('官网')
    })

    it('提交新增资产表单时调用 POST /assets', async () => {
        request.post.mockResolvedValue({ code: 200, data: 'ok' })
        const wrapper = mount(AssetManagement, {
            global: { plugins: [ElementPlus] }
        })
        await flushPromises()

        // 打开新增弹窗并填写表单
        await wrapper.findAll('button').find(b => b.text().includes('新增资产')).trigger('click')
        await flushPromises()

        const nameInput = wrapper.findAll('input').find(i => i.attributes('placeholder') === '请输入资产名称')
        const targetInput = wrapper.findAll('input').find(i => i.attributes('placeholder')?.includes('192.168.1.1'))
        expect(nameInput).toBeTruthy()
        expect(targetInput).toBeTruthy()
        await nameInput.setValue('测试资产')
        await targetInput.setValue('https://test.example.com')

        // 类型选择（Element Plus select 交互较重，直接对组件状态提交）
        const vm = wrapper.vm
        vm.formData.assetName = '测试资产'
        vm.formData.target = 'https://test.example.com'
        vm.formData.assetType = 'URL'
        vm.formData.status = 1

        await wrapper.findAll('button').find(b => b.text() === '确定').trigger('click')
        await flushPromises()

        expect(request.post).toHaveBeenCalledWith('/assets', expect.objectContaining({
            assetName: '测试资产',
            target: 'https://test.example.com',
            assetType: 'URL'
        }))
    })
})
