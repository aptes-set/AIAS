/**
 * 登录态存储与启动恢复。
 *
 * - access token 只放 sessionStorage（短生命周期，降低 XSS 暴露面）；
 * - refresh token 在“记住我”时放 localStorage（7 天），否则 sessionStorage；
 * - 新窗口/新浏览器会话启动时，用 refresh token 静默换 access token，
 *   无需用户重新登录。
 */
import axios from 'axios'

const ACCESS = 'access_token'
const REFRESH = 'refresh_token'
const USERNAME = 'username'
const PERMISSIONS = 'permissions'
const PERMISSIONS_AT = 'permissions_fetched_at'
const REMEMBER = 'sx_remember'

function rememberEnabled() {
  return localStorage.getItem(REMEMBER) === '1'
}

export function getAccessToken() {
  return sessionStorage.getItem(ACCESS) || localStorage.getItem(ACCESS) || ''
}

export function getRefreshToken() {
  return localStorage.getItem(REFRESH) || sessionStorage.getItem(REFRESH) || ''
}

export function getUsername() {
  return sessionStorage.getItem(USERNAME) || localStorage.getItem(USERNAME) || ''
}

export function getPermissions() {
  const raw = sessionStorage.getItem(PERMISSIONS) || localStorage.getItem(PERMISSIONS) || '[]'
  try {
    return JSON.parse(raw)
  } catch (e) {
    return []
  }
}

export function getPermissionsFetchedAt() {
  return Number(sessionStorage.getItem(PERMISSIONS_AT) || localStorage.getItem(PERMISSIONS_AT) || 0)
}

export function saveSession({ accessToken, refreshToken, username }, remember = true) {
  localStorage.setItem(REMEMBER, remember ? '1' : '0')
  // 清掉另一种存储，避免“取消记住我”后旧 refresh 还留在 localStorage
  localStorage.removeItem(ACCESS)
  sessionStorage.removeItem(ACCESS)
  localStorage.removeItem(REFRESH)
  sessionStorage.removeItem(REFRESH)

  sessionStorage.setItem(ACCESS, accessToken)
  if (remember) {
    localStorage.setItem(REFRESH, refreshToken)
  } else {
    sessionStorage.setItem(REFRESH, refreshToken)
  }
  if (username) {
    sessionStorage.setItem(USERNAME, username)
    if (remember) localStorage.setItem(USERNAME, username)
    else localStorage.removeItem(USERNAME)
  }
}

export function saveAccessToken(token) {
  sessionStorage.setItem(ACCESS, token)
}

export function saveRefreshToken(token) {
  if (rememberEnabled()) localStorage.setItem(REFRESH, token)
  else sessionStorage.setItem(REFRESH, token)
}

export function savePermissions(list) {
  const raw = JSON.stringify(list || [])
  sessionStorage.setItem(PERMISSIONS, raw)
  sessionStorage.setItem(PERMISSIONS_AT, String(Date.now()))
  if (rememberEnabled()) {
    localStorage.setItem(PERMISSIONS, raw)
    localStorage.setItem(PERMISSIONS_AT, String(Date.now()))
  } else {
    localStorage.removeItem(PERMISSIONS)
    localStorage.removeItem(PERMISSIONS_AT)
  }
}

export function clearSession() {
  for (const storage of [localStorage, sessionStorage]) {
    storage.removeItem(ACCESS)
    storage.removeItem(REFRESH)
    storage.removeItem(USERNAME)
    storage.removeItem(PERMISSIONS)
    storage.removeItem(PERMISSIONS_AT)
    storage.removeItem('must_change_password')
  }
}

let bootstrapPromise = null

/**
 * 启动时静默恢复登录。返回是否已有可用 access token。
 * 并发调用共享同一个 promise，避免多个导航触发多次 refresh。
 */
export async function bootstrapSession() {
  if (getAccessToken()) return true
  const refreshToken = getRefreshToken()
  if (!refreshToken) return false
  if (bootstrapPromise) return bootstrapPromise

  bootstrapPromise = (async () => {
    try {
      const resp = await axios.post('/api/auth/refresh', { refreshToken }, {
        headers: { 'Content-Type': 'application/json' },
        timeout: 10000
      })
      const data = resp.data?.data
      if (resp.data?.code !== 200 || !data?.accessToken) {
        clearSession()
        return false
      }
      saveAccessToken(data.accessToken)
      saveRefreshToken(data.refreshToken)
      if (data.username) sessionStorage.setItem(USERNAME, data.username)
      if (data.mustChangePassword) {
        sessionStorage.setItem('must_change_password', '1')
      } else {
        sessionStorage.setItem('must_change_password', '0')
      }
      try {
        const perm = await axios.get('/api/user/permissions', {
          headers: { Authorization: `Bearer ${data.accessToken}` },
          timeout: 10000
        })
        if (perm.data?.code === 200) savePermissions(perm.data.data || [])
      } catch (e) {
        // 权限失败不影响登录态恢复
      }
      return true
    } catch (e) {
      clearSession()
      return false
    } finally {
      bootstrapPromise = null
    }
  })()
  return bootstrapPromise
}
