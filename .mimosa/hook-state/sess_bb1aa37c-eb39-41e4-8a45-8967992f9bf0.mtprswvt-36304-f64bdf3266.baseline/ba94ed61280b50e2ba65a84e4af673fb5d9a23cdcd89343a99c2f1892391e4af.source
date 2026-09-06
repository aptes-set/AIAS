import { defineStore } from 'pinia'
import request from '@/utils/request'

// 权限缓存有效期（毫秒）：到期后路由/按钮判断前会向后端重新拉取，
// 解决"管理员改权限后前端永远显示旧权限"的不同步问题。
// 为让权限变更更快生效，TTL 从 5 分钟缩短为 1 分钟。
const PERMISSIONS_TTL = 1 * 60 * 1000

export const useUserStore = defineStore('user', {
    state: () => ({
        username: localStorage.getItem('username') || '',
        permissions: JSON.parse(localStorage.getItem('permissions') || '[]'),
        permissionsFetchedAt: Number(localStorage.getItem('permissions_fetched_at') || 0)
    }),
    actions: {
        // 登录成功后保存用户信息和权限
        setLoginInfo(data) {
            this.username = data.username || ''
            this.permissions = data.permissions || []
            this.permissionsFetchedAt = Date.now()
            localStorage.setItem('username', this.username)
            localStorage.setItem('permissions', JSON.stringify(this.permissions))
            localStorage.setItem('permissions_fetched_at', String(this.permissionsFetchedAt))
        },
        // 判断是否有某个权限编码；缓存过期时自动向后端同步一次
        async hasPermissionAsync(code) {
            await this.refreshPermissionsIfNeeded()
            return this.hasPermission(code)
        },
        // 同步判断（同步场景使用本地缓存）
        hasPermission(code) {
            return this.permissions.includes(code)
        },
        // 立即拉取最新权限并更新缓存（用户中心"刷新权限"按钮 / 权限变更后主动调用）。
        // 返回 true 表示拉取并更新成功。
        async refreshPermissions() {
            if (!localStorage.getItem('access_token')) return false
            try {
                const res = await request.get('/user/permissions')
                if (res.code === 200 && Array.isArray(res.data)) {
                    this.permissions = res.data
                    this.permissionsFetchedAt = Date.now()
                    localStorage.setItem('permissions', JSON.stringify(this.permissions))
                    localStorage.setItem('permissions_fetched_at', String(this.permissionsFetchedAt))
                    return true
                }
            } catch (e) {
                // 拉取失败保留旧权限，避免权限接口抖动导致页面不可用
            }
            return false
        },
        // 权限缓存过期或缺失时向后端拉取最新权限；失败时保留本地缓存不阻断页面
        async refreshPermissionsIfNeeded() {
            if (!localStorage.getItem('access_token')) return
            const fresh = Date.now() - this.permissionsFetchedAt < PERMISSIONS_TTL
            if (fresh && this.permissions.length > 0) return
            await this.refreshPermissions()
        },
        // 退出登录清除信息
        logout() {
            this.username = ''
            this.permissions = []
            this.permissionsFetchedAt = 0
            localStorage.removeItem('access_token')
            localStorage.removeItem('refresh_token')
            localStorage.removeItem('username')
            localStorage.removeItem('permissions')
            localStorage.removeItem('permissions_fetched_at')
            localStorage.removeItem('must_change_password')
        }
    }
})
