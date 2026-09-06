import axios from 'axios'
import { ElMessage } from 'element-plus'
import router from '@/router'

// 创建 axios 实例
const request = axios.create({
    baseURL: '/api',
    timeout: 30000  // 公网隧道链路较慢，放宽到 30s 减少误超时
})

// 请求拦截器：附加 access token
request.interceptors.request.use(
    (config) => {
        const token = localStorage.getItem('access_token')
        if (token) {
            config.headers.Authorization = `Bearer ${token}`
        }
        return config
    },
    (error) => Promise.reject(error)
)

// 响应拦截器：统一处理返回结果和错误，并实现自动刷新
let isRefreshing = false
let pendingRequests = [] // 等待刷新的请求队列

// 执行队列中的请求
function flushPendingRequests(error = null) {
    pendingRequests.forEach(({ resolve, reject }) => {
        if (error) {
            reject(error)
        } else {
            resolve()
        }
    })
    pendingRequests = []
}

// 跳转登录页并清理状态
function redirectToLogin() {
    localStorage.removeItem('access_token')
    localStorage.removeItem('refresh_token')
    localStorage.removeItem('username')
    localStorage.removeItem('permissions')
    ElMessage.error('登录已过期，请重新登录')
    router.push('/login').catch(() => {})
    setTimeout(() => {
        window.location.href = '/login'
    }, 100)
}

// 刷新 access token
async function refreshAccessToken() {
    const refreshToken = localStorage.getItem('refresh_token')
    if (!refreshToken) {
        throw new Error('No refresh token')
    }
    try {
        const response = await axios.post('/api/auth/refresh', { refreshToken }, {
            headers: { 'Content-Type': 'application/json' }
        })
        if (response.data?.code === 200) {
            const { accessToken, refreshToken: newRefreshToken } = response.data.data
            localStorage.setItem('access_token', accessToken)
            localStorage.setItem('refresh_token', newRefreshToken)
            return accessToken
        } else {
            throw new Error(response.data?.message || '刷新失败')
        }
    } catch (error) {
        throw error
    }
}

request.interceptors.response.use(
    (response) => {
        const res = response.data

        // 如果返回对象中没有 code 字段，说明不是统一 Result 格式，直接返回原始数据
        if (res && typeof res === 'object' && 'code' in res) {
            if (res.code === 200) {
                return res
            }
            // 业务错误（非 401）
            ElMessage.error(res.message || res.msg || '请求失败')
            return Promise.reject(new Error(res.message || '业务错误'))
        }

        // 裸 JSON（如验证码接口）直接返回
        return res
    },
    async (error) => {
        const originalRequest = error.config

        // 如果是 401 且不是刷新接口本身，尝试刷新 token
        if (error.response && error.response.status === 401 && !originalRequest._retry) {
            if (isRefreshing) {
                return new Promise((resolve, reject) => {
                    pendingRequests.push({ resolve, reject });
                }).then(() => {
                    originalRequest._retry = true;
                    return request(originalRequest);
                }).catch(err => Promise.reject(err));
            }

            originalRequest._retry = true
            isRefreshing = true

            try {
                const newToken = await refreshAccessToken()
                // 刷新成功，更新原请求的 Authorization 头
                originalRequest.headers.Authorization = `Bearer ${newToken}`
                // 处理队列中的请求
                flushPendingRequests()
                return request(originalRequest)
            } catch (refreshError) {
                // 刷新失败，清除状态并跳转登录
                flushPendingRequests(refreshError)
                redirectToLogin()
                return Promise.reject(refreshError)
            } finally {
                isRefreshing = false
            }
        }

        // 其他错误处理
        if (error.response) {
            const status = error.response.status
            if (status === 401) {
                // 刷新接口本身返回 401，直接跳转登录
                redirectToLogin()
            } else if (status === 403) {
                ElMessage.error('没有权限访问')
            } else if (status >= 500) {
                ElMessage.error('服务器内部错误')
            } else {
                ElMessage.error(error.response.data?.message || '请求失败')
            }
        } else {
            ElMessage.error('网络连接异常，请检查网络')
        }
        return Promise.reject(error)
    }
)

export default request