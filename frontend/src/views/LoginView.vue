<template>
  <div class="login-container">
    <div class="bg-grid" aria-hidden="true"></div>
    <div class="bg-glow" aria-hidden="true"></div>
    <el-card class="login-card glass-card">
      <h2 class="auth-title">Sentinel-X 安全运营平台</h2>
      <el-form :model="form" :rules="rules" ref="formRef" label-width="0">
        <el-form-item prop="username">
          <el-input v-model="form.username" placeholder="用户名" />
        </el-form-item>
        <el-form-item prop="password">
          <el-input v-model="form.password" type="password" placeholder="密码" show-password />
        </el-form-item>
        <el-form-item prop="captchaCode">
          <div class="captcha-row">
            <el-input v-model="form.captchaCode" placeholder="验证码" />
            <img v-if="captchaImage" :src="captchaImage" alt="验证码" class="captcha-img" @click="fetchCaptcha" />
          </div>
        </el-form-item>
        <div class="remember-row">
          <el-checkbox v-model="form.remember">记住我（7 天内免登录）</el-checkbox>
        </div>
        <el-button type="primary" class="login-btn" :loading="loading" @click="handleLogin">
          登录
        </el-button>
      </el-form>
      <div class="register-link">
        <router-link to="/register">注册账号</router-link>
      </div>
      <div class="back-home-link">
        <router-link to="/welcome">← 返回首页</router-link>
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import request from '@/utils/request'
import { useUserStore } from '@/store/user'
import { saveSession } from '@/utils/auth'
import router from '@/router'

const formRef = ref(null)
const loading = ref(false)
const captchaImage = ref('')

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

onMounted(() => {
  fetchCaptcha()
})

async function fetchCaptcha() {
  try {
    const res = await request.get('/captcha')
    // 后端 /captcha 返回裸 JSON：{ captchaId, image }
    if (res.captchaId && res.image) {
      form.captchaId = res.captchaId
      captchaImage.value = 'data:image/png;base64,' + res.image
    } else {
      ElMessage.error('验证码数据格式错误')
    }
  } catch (e) {
    ElMessage.error('验证码加载失败')
  }
}

async function handleLogin() {
  formRef.value.validate(async (valid) => {
    if (!valid) return
    loading.value = true
    try {
      const res = await request.post('/auth/login', form)
      if (res.code === 200) {
        const data = res.data
        // access 放 sessionStorage，refresh 按“记住我”放 localStorage/sessionStorage
        saveSession({
          accessToken: data.accessToken,
          refreshToken: data.refreshToken,
          username: data.username
        }, form.remember)

        // 获取当前用户权限列表
        try {
          const permRes = await request.get('/user/permissions')
          if (permRes.code === 200) {
            userStore.setUser({
              username: data.username,
              permissions: permRes.data
            })
          } else {
            userStore.setUser({ username: data.username, permissions: [] })
          }
        } catch (e) {
          // 权限获取失败，仍登录成功但权限为空
          userStore.setUser({ username: data.username, permissions: [] })
        }

        // 首次登录/被管理员重置密码：强制跳转用户中心修改密码
        if (data.mustChangePassword) {
          sessionStorage.setItem('must_change_password', '1')
          ElMessage.warning('首次登录（或密码被重置），请先修改密码')
          router.push('/user-center')
        } else {
          sessionStorage.setItem('must_change_password', '0')
          ElMessage.success('登录成功')
          router.push('/')
        }
      } else {
        ElMessage.error(res.message || '登录失败')
        fetchCaptcha()
      }
    } catch (e) {
      fetchCaptcha()
    } finally {
      loading.value = false
    }
  })
}
</script>

<style scoped>
.login-container {
  position: relative;
  height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: auto;
  padding: 16px;
  background: #0b0f1a;
}
/* 毛玻璃卡片（不支持 backdrop-filter 时 theme.css 会降级为纯色） */
.login-card {
  position: relative;
  z-index: 1;
  width: min(400px, calc(100vw - 32px));
  padding: 28px;
  background: rgba(255, 255, 255, 0.04);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  border: 1px solid rgba(255, 255, 255, 0.08);
  box-shadow: 0 8px 32px rgba(0, 0, 0, 0.4);
}
.auth-title {
  margin: 0 0 24px;
  text-align: center;
  font-size: 20px;
  letter-spacing: 0.5px;
  background: linear-gradient(90deg, #4f8cf7, #00d4ff);
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
}
/* 登录按钮套用全局渐变主样式，这里补充发光 */
.login-btn {
  width: 100%;
  margin-top: 4px;
  border: none;
}
.remember-row {
  display: flex;
  justify-content: flex-start;
  margin: 2px 0 10px;
}
.captcha-row {
  display: flex;
  gap: 8px;
}
.captcha-img {
  height: 40px;
  cursor: pointer;
  border-radius: 6px;
  border: 1px solid rgba(255, 255, 255, 0.08);
}
.register-link {
  margin-top: 12px;
  text-align: center;
  color: #94a3b8;
}
.register-link a {
  color: #4f8cf7;
  text-decoration: none;
  transition: color 0.2s ease, text-shadow 0.2s ease;
}
.register-link a:hover {
  color: #00d4ff;
  text-shadow: 0 0 8px rgba(0, 212, 255, 0.5);
}
.back-home-link {
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid rgba(255, 255, 255, 0.06);
  text-align: center;
}
.back-home-link a {
  color: #64748b;
  font-size: 13px;
  text-decoration: none;
  transition: color 0.2s ease;
}
.back-home-link a:hover {
  color: #00d4ff;
}
</style>

<style>
/* 输入框聚焦发光（登录/注册页共用）：:deep 不适用于此处的全局表单，走全局选择器 */
.login-container .el-input__wrapper,
.register-container .el-input__wrapper {
  border-radius: 8px;
}
.login-container .el-input__wrapper.is-focus,
.register-container .el-input__wrapper.is-focus {
  box-shadow:
    0 0 0 1px rgba(79, 140, 247, 0.6) inset,
    0 0 14px rgba(79, 140, 247, 0.35);
}
</style>