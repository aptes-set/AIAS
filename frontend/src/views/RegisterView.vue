<template>
  <div class="register-container">
    <div class="bg-grid" aria-hidden="true"></div>
    <div class="bg-glow" aria-hidden="true"></div>
    <el-card class="register-card">
      <h2 class="auth-title">注册 Sentinel-X 账号</h2>
      <el-form :model="form" :rules="rules" ref="formRef" label-width="0">
        <el-form-item prop="username">
          <el-input v-model="form.username" placeholder="用户名（3-20位）" />
        </el-form-item>
        <el-form-item prop="password">
          <el-input
              v-model="form.password"
              type="password"
              placeholder="密码（6-30位）"
              show-password
          />
        </el-form-item>
        <el-form-item prop="confirmPassword">
          <el-input
              v-model="form.confirmPassword"
              type="password"
              placeholder="确认密码"
              show-password
          />
        </el-form-item>
        <el-form-item prop="captchaCode">
          <div class="captcha-row">
            <el-input v-model="form.captchaCode" placeholder="验证码" />
            <img
                v-if="captchaImage"
                :src="captchaImage"
                alt="验证码"
                class="captcha-img"
                @click="fetchCaptcha"
            />
          </div>
        </el-form-item>
        <el-button type="primary" class="register-btn" :loading="loading" @click="handleRegister">
          注册
        </el-button>
      </el-form>
      <div class="login-link">
        已有账号？<router-link to="/login">去登录</router-link>
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import request from '@/utils/request'
import router from '@/router'

const formRef = ref(null)
const loading = ref(false)
const captchaImage = ref('')

const form = reactive({
  username: '',
  password: '',
  confirmPassword: '',
  captchaId: '',
  captchaCode: ''
})

// 自定义校验：确认密码必须与密码一致
const validateConfirmPassword = (rule, value, callback) => {
  if (value !== form.password) {
    callback(new Error('两次输入的密码不一致'))
  } else {
    callback()
  }
}

const rules = {
  username: [
    { required: true, message: '请输入用户名', trigger: 'blur' },
    { min: 3, max: 20, message: '用户名长度必须在3-20之间', trigger: 'blur' }
  ],
  password: [
    { required: true, message: '请输入密码', trigger: 'blur' },
    { min: 6, max: 30, message: '密码长度必须在6-30之间', trigger: 'blur' }
  ],
  confirmPassword: [
    { required: true, message: '请再次输入密码', trigger: 'blur' },
    { validator: validateConfirmPassword, trigger: 'blur' }
  ],
  captchaCode: [{ required: true, message: '请输入验证码', trigger: 'blur' }]
}

onMounted(() => {
  fetchCaptcha()
})

// 获取验证码
async function fetchCaptcha() {
  try {
    const res = await request.get('/captcha')
    if (res.captchaId && res.image) {
      form.captchaId = res.captchaId
      captchaImage.value = 'data:image/png;base64,' + res.image
      form.captchaCode = ''  // 清空输入
    } else {
      ElMessage.error('验证码数据格式错误')
    }
  } catch (e) {
    ElMessage.error('验证码加载失败')
  }
}

// 提交注册
async function handleRegister() {
  if (!formRef.value) return
  await formRef.value.validate(async (valid) => {
    if (!valid) return
    loading.value = true
    try {
      // 请求注册接口
      const res = await request.post('/auth/register', {
        username: form.username,
        password: form.password,
        captchaId: form.captchaId,
        captchaCode: form.captchaCode
      })
      if (res.code === 200) {
        ElMessage.success('注册成功，请登录')
        // 跳转登录页并携带用户名（可选）
        router.push({ path: '/login', query: { username: form.username } })
      } else {
        ElMessage.error(res.message || '注册失败')
        fetchCaptcha() // 刷新验证码
      }
    } catch (e) {
      // 请求失败（业务错误、网络错误等），刷新验证码
      fetchCaptcha()
    } finally {
      loading.value = false
    }
  })
}
</script>

<style scoped>
.register-container {
  position: relative;
  height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: auto;
  padding: 16px;
  background: #0b0f1a; /* 与登录页背景一致 */
}
.register-card {
  position: relative;
  z-index: 1;
  width: min(420px, calc(100vw - 32px));
  padding: 28px;
  background: rgba(255, 255, 255, 0.04);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  border: 1px solid rgba(255, 255, 255, 0.08);
  box-shadow: 0 8px 32px rgba(0, 0, 0, 0.4);
}
.auth-title {
  text-align: center;
  margin-bottom: 20px;
  font-size: 20px;
  letter-spacing: 0.5px;
  background: linear-gradient(90deg, #4f8cf7, #00d4ff);
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
}
.register-btn {
  width: 100%;
  margin-top: 4px;
  border: none;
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
.login-link {
  margin-top: 12px;
  text-align: center;
  font-size: 14px;
  color: #94a3b8;
}
.login-link a {
  color: #4f8cf7;
  text-decoration: none;
  transition: color 0.2s ease, text-shadow 0.2s ease;
}
.login-link a:hover {
  color: #00d4ff;
  text-shadow: 0 0 8px rgba(0, 212, 255, 0.5);
}
</style>