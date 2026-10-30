import { defineStore } from 'pinia'
import request from '@/utils/request'
import {
    clearSession,
    getPermissions,
    getPermissionsFetchedAt,
    getUsername,
    savePermissions
} from '@/utils/auth'

const PERMISSIONS_TTL = 1 * 60 * 1000

export const useUserStore = defineStore('user', {
    state: () => ({
        username: getUsername(),
        permissions: getPermissions(),
        permissionsFetchedAt: getPermissionsFetchedAt(),
        viewMode: localStorage.getItem('view_mode') || 'simple'
    }),
    actions: {
        setUser(data) {
            this.username = data.username || ''
            this.permissions = data.permissions || []
            this.permissionsFetchedAt = Date.now()
            sessionStorage.setItem('username', this.username)
            if (localStorage.getItem('sx_remember') === '1') {
                localStorage.setItem('username', this.username)
            }
            savePermissions(this.permissions)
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
                savePermissions(this.permissions)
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
            clearSession()
            // 保留 view_mode，切换用户不重置偏好
        }
    }
})