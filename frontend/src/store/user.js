import { defineStore } from 'pinia'
import request from '@/utils/request'

const PERMISSIONS_TTL = 1 * 60 * 1000

export const useUserStore = defineStore('user', {
    state: () => ({
        username: sessionStorage.getItem('username') || '',
        permissions: JSON.parse(sessionStorage.getItem('permissions') || '[]'),
        permissionsFetchedAt: Number(sessionStorage.getItem('permissions_fetched_at') || 0),
        viewMode: localStorage.getItem('view_mode') || 'simple'
    }),
    actions: {
        setUser(data) {
            this.username = data.username || ''
            this.permissions = data.permissions || []
            this.permissionsFetchedAt = Date.now()
            sessionStorage.setItem('username', this.username)
            sessionStorage.setItem('permissions', JSON.stringify(this.permissions))
            sessionStorage.setItem('permissions_fetched_at', String(this.permissionsFetchedAt))
        },
        async hasPermissionAsync(code) {
            await this.refreshPermissionsIfNeeded()
            return this.hasPermission(code)
        },
        hasPermission(code) {
            return this.permissions.includes(code)
        },
        async refreshPermissionsIfNeeded() {
            if (Date.now() - this.permissionsFetchedAt > PERMISSIONS_TTL) {
                await this.refreshPermissions()
            }
        },
        async refreshPermissions() {
            try {
                const res = await request.get('/user/permissions')
                this.permissions = res.data
                this.permissionsFetchedAt = Date.now()
                sessionStorage.setItem('permissions', JSON.stringify(this.permissions))
                sessionStorage.setItem('permissions_fetched_at', String(this.permissionsFetchedAt))
                return true
            } catch (e) {
                // 静默失败，保留旧权限；调用方据返回值决定提示
                return false
            }
        },
        setViewMode(mode) {
            if (mode !== 'simple' && mode !== 'expert') return
            this.viewMode = mode
            localStorage.setItem('view_mode', mode)
        },
        toggleViewMode() {
            this.setViewMode(this.viewMode === 'expert' ? 'simple' : 'expert')
        },
        logout() {
            this.username = ''
            this.permissions = []
            this.permissionsFetchedAt = 0
            sessionStorage.removeItem('access_token')
            sessionStorage.removeItem('refresh_token')
            sessionStorage.removeItem('username')
            sessionStorage.removeItem('permissions')
            sessionStorage.removeItem('permissions_fetched_at')
            sessionStorage.removeItem('must_change_password')
            // 保留 view_mode，切换用户不重置偏好
        }
    }
})