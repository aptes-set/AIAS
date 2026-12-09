import axios from 'axios'
import { ElMessage } from 'element-plus'
import router from '@/router'
import {
    clearSession,
    getAccessToken,
    getRefreshToken,
    saveAccessToken,
    saveRefreshToken
} from '@/utils/auth'

// 创建 axios 实例
const request = axios.create({
    baseURL: '/api',
    timeout: 30000  // 公网隧道链路较慢，放宽到 30s 减少误超时
})

// 请求拦截器：附加 access token
request.interceptors.request.use(
    (config) => {
        const token = getAccessToken()
        if (token) {
            config.headers.Authorization = `Bearer ${token}`
        }
        return config
    },
    (error) => Promise.reject(error)
)

// 响应拦截器：统一处理返回结果和错误，并实现自动刷新
let refreshPromise = null
let lastRateToastAt = 0

// 跳转登录页并清理状态
function redirectToLogin() {
    clearSession()
    ElMessage.error('登录已过期，请重新登录')
    router.push('/welcome').catch(() => {})
}

// 刷新 access token
async function refreshAccessToken() {
    const refreshToken = getRefreshToken()
    if (!refreshToken) {
        throw new Error('No refresh token')
    }
    // 必须带超时：刷新挂起会让所有 401 队列永久 await
    const response = await axios.post('/api/auth/refresh', { refreshToken }, {
        headers: { 'Content-Type': 'application/json' },
        timeout: 10000
    })
    if (response.data?.code === 200) {
        const { accessToken, refreshToken: newRefreshToken } = response.data.data
        saveAccessToken(accessToken)
        saveRefreshToken(newRefreshToken)
        return accessToken
    }
    throw new Error(response.data?.message || '刷新失败')
}

request.interceptors.response.use(
    (response) => {
        const res = response.data

        // 如果返回对象中没有 code 字段，说明不是统一 Result 格式，直接返回原始数据
        if (res && typeof res === 'object' && 'code' in res) {
            if (res.code === 200) {
                return res
            }
            if (!response.config?.silent) {
                ElMessage.error(res.message || res.msg || '请求失败')
            }
            return Promise.reject(new Error(res.message || '业务错误'))
        }

        // 裸 JSON（如验证码接口）直接返回
        return res
    },
    async (error) => {
        const originalRequest = error.config

        // 如果是 401 且不是刷新接口本身，尝试刷新 token
        if (error.response && error.response.status === 401 && !originalRequest._retry) {
            originalRequest._retry = true
            // 单例 refreshPromise：并发 401 共享同一次刷新，避免轮换 token 互相失效
            if (!refreshPromise) {
                refreshPromise = refreshAccessToken().finally(() => {
                    refreshPromise = null
                })
            }
            try {
                const newToken = await refreshPromise
                originalRequest.headers = originalRequest.headers || {}
                originalRequest.headers.Authorization = `Bearer ${newToken}`
                return request(originalRequest)
            } catch (refreshError) {
                redirectToLogin()
                return Promise.reject(refreshError)
            }
        }

        // Optional endpoints (tree/report/evidence) can fail without a toast.
        if (originalRequest?.silent) {
            return Promise.reject(error)
        }

        // 其他错误处理
        if (error.response) {
            const status = error.response.status
            const serverMsg = error.response.data?.message
            if (status === 401) {
                // 刷新接口本身返回 401，直接跳转登录
                redirectToLogin()
            } else if (status === 429) {
                // 限流提示 30 秒最多一次，避免轮询/批量任务刷屏
                const now = Date.now()
                if (now - lastRateToastAt > 30000) {
                    lastRateToastAt = now
                    ElMessage.warning('AI 请求过于频繁，已自动放慢；请稍后再试')
                }
                error.message = '请求过于频繁，请稍后再试'
            } else if (status === 403) {
                ElMessage.error('没有权限访问')
                error.message = '没有权限访问该资源'
            } else if (status >= 500) {
                ElMessage.error('服务器内部错误')
                // 页面内 inline-error 直接展示这句话，不把 axios 的英文原文漏给用户
                error.message = `服务暂时不可用（HTTP ${status}），请稍后重试`
            } else {
                ElMessage.error(serverMsg || '请求失败')
                error.message = serverMsg || `请求失败（HTTP ${status}）`
            }
        } else {
            ElMessage.error('网络连接异常，请检查网络')
            error.message = '网络连接异常，请检查网络'
        }
        return Promise.reject(error)
    }
)

export default request