<template>
  <div class="login-page">
    <main class="login-card">
      <div class="login-brand">
        <span class="login-brand__mark">A</span>
        <div>
          <div style="font-size: 14px; font-weight: 650">AIAS</div>
          <div class="small">安全运营工作台 · 8.0</div>
        </div>
      </div>

      <h1 class="login-title">登录</h1>
      <p class="login-sub">使用你的账户继续。</p>

      <el-form ref="formRef" :model="form" :rules="rules" label-position="top" @submit.prevent="handleLogin">
        <el-form-item label="用户名" prop="username">
          <el-input v-model="form.username" placeholder="用户名" autocomplete="username" />
        </el-form-item>
        <el-form-item label="密码" prop="password">
          <el-input v-model="form.password" type="password" placeholder="密码" show-password autocomplete="current-password" @keyup.enter="handleLogin" />
        </el-form-item>
        <el-form-item label="验证码" prop="captchaCode">
          <div class="login-captcha">
            <el-input v-model="form.captchaCode" placeholder="验证码" @keyup.enter="handleLogin" />
            <img v-if="captchaImage" :src="captchaImage" alt="验证码" @click="fetchCaptcha" />
          </div>
        </el-form-item>
        <el-checkbox v-model="form.remember">记住我（7 天）</el-checkbox>
        <div class="login-actions">
          <el-button type="primary" :loading="loading" @click="handleLogin">登录</el-button>
        </div>
      </el-form>

      <div class="login-links">
        <router-link to="/welcome">返回首页</router-link>
        <router-link v-if="showRegister" to="/register">注册账号</router-link>
      </div>
    </main>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import request from '@/utils/request'
import { useUserStore } from '@/store/user'
import { saveSession } from '@/utils/auth'
import router from '@/router'

const formRef = ref(null)
const loading = ref(false)
const captchaImage = ref('')
const showRegister = false

const form = reactive({
  username: '',
  password: '',
  captchaId: '',
  captchaCode: '',
  remember: localStorage.getItem('sx_remember') !== '0'
})

const rules = {
  username: [{ required: true, message: '请输入用户名', trigger: 'blur' }],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }],
  captchaCode: [{ required: true, message: '请输入验证码', trigger: 'blur' }]
}

const userStore = useUserStore()

onMounted(fetchCaptcha)

async function fetchCaptcha() {
  try {
    const res = await request.get('/captcha')
    if (res.captchaId && res.image) {
      form.captchaId = res.captchaId
      captchaImage.value = `data:image/png;base64,${res.image}`
    }
  } catch {
    // The login form remains usable; the error is shown by the request layer.
  }
}

async function handleLogin() {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return
  loading.value = true
  try {
    const res = await request.post('/auth/login', form)
    if (res.code === 200) {
      const data = res.data
      saveSession({
        accessToken: data.accessToken,
        refreshToken: data.refreshToken,
        username: data.username
      }, form.remember)

      try {
        const permRes = await request.get('/user/permissions')
        userStore.setUser({ username: data.username, permissions: permRes.data || [] })
      } catch {
        userStore.setUser({ username: data.username, permissions: [] })
      }

      if (data.mustChangePassword) {
        sessionStorage.setItem('must_change_password', '1')
        ElMessage.warning('请先修改密码')
        router.push('/settings/account')
      } else {
        sessionStorage.setItem('must_change_password', '0')
        ElMessage.success('登录成功')
        router.push('/')
      }
    } else {
      ElMessage.error(res.message || '登录失败')
      fetchCaptcha()
    }
  } catch {
    fetchCaptcha()
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login-page {
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: 24px;
  background: var(--bg);
}
.login-card {
  width: min(400px, 100%);
  padding: 32px;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow);
}
.login-brand {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 28px;
}
.login-brand__mark {
  width: 34px;
  height: 34px;
  display: grid;
  place-items: center;
  border-radius: 10px;
  background: var(--blue);
  color: #fff;
  font-size: 13px;
  font-weight: 700;
}
.login-title {
  margin: 0;
  font-size: 26px;
  font-weight: 700;
  letter-spacing: -0.04em;
}
.login-sub {
  margin: 6px 0 24px;
  color: var(--text-2);
  font-size: 13px;
}
.login-card :deep(.el-form-item) {
  margin-bottom: 16px;
}
.login-card :deep(.el-form-item__label) {
  padding-bottom: 6px;
  color: var(--text-2);
  font-size: 12px;
}
.login-captcha {
  display: flex;
  gap: 8px;
  width: 100%;
}
.login-captcha img {
  width: 112px;
  height: 40px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  cursor: pointer;
  object-fit: cover;
}
.login-actions {
  margin-top: 20px;
}
.login-actions .el-button {
  width: 100%;
  height: 40px;
}
.login-links {
  display: flex;
  justify-content: center;
  gap: 16px;
  margin-top: 20px;
  color: var(--text-3);
  font-size: 12px;
}
</style>
