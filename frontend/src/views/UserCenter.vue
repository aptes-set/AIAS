<template>
  <div class="user-center">
    <!-- 个人信息卡片 -->
    <el-card shadow="never" class="profile-card">
      <template #header>
        <div class="profile-header">
          <span>个人信息</span>
          <el-button size="small" :loading="refreshPermLoading" @click="handleRefreshPermissions">
            刷新权限
          </el-button>
        </div>
      </template>
      <el-alert
          v-if="profile.mustChangePassword"
          title="首次登录（或密码被重置）：请尽快修改密码后再使用系统其他功能"
          type="warning" :closable="false" show-icon class="force-change-alert"
      />
      <el-descriptions :column="1" border>
        <el-descriptions-item label="用户名">{{ profile.username || '暂无' }}</el-descriptions-item>
        <el-descriptions-item label="状态">
          <el-tag :type="profile.status === 1 ? 'success' : 'danger'">
            {{ profile.status === 1 ? '正常' : '禁用' }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="最后登录IP">{{ profile.lastLoginIp || '暂无' }}</el-descriptions-item>
        <el-descriptions-item label="最后登录时间">{{ profile.lastLoginTime || '暂无' }}</el-descriptions-item>
      </el-descriptions>
    </el-card>

    <!-- 修改密码卡片 -->
    <el-card shadow="never" class="password-card">
      <template #header>
        <span>修改密码</span>
      </template>
      <el-form
          ref="passwordFormRef"
          :model="passwordForm"
          :rules="passwordRules"
          label-width="100px"
          style="max-width: 500px"
      >
        <el-form-item label="旧密码" prop="oldPassword">
          <el-input
              v-model="passwordForm.oldPassword"
              type="password"
              placeholder="请输入旧密码"
              show-password
          />
        </el-form-item>
        <el-form-item label="新密码" prop="newPassword">
          <el-input
              v-model="passwordForm.newPassword"
              type="password"
              placeholder="请输入新密码（至少6位）"
              show-password
          />
        </el-form-item>
        <el-form-item label="确认新密码" prop="confirmPassword">
          <el-input
              v-model="passwordForm.confirmPassword"
              type="password"
              placeholder="请再次输入新密码"
              show-password
          />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="passwordLoading" @click="handleUpdatePassword">
            修改密码
          </el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <!-- 退出登录 -->
    <el-card shadow="never" class="logout-card">
      <template #header>
        <span>账号操作</span>
      </template>
      <div class="account-actions">
        <el-button type="primary" :loading="switchLoading" @click="handleSwitchAccount">
          切换账号
        </el-button>
        <el-button type="danger" :loading="logoutLoading" @click="handleLogout">
          退出登录
        </el-button>
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRouter } from 'vue-router'
import request from '@/utils/request'
import { useUserStore } from '@/store/user'

const router = useRouter()
const userStore = useUserStore()

// 个人信息
const profile = reactive({
  username: '',
  status: 0,
  lastLoginIp: '',
  lastLoginTime: '',
  mustChangePassword: false
})

// 刷新权限按钮状态
const refreshPermLoading = ref(false)

// 立即拉取最新权限并更新前端缓存
async function handleRefreshPermissions() {
  refreshPermLoading.value = true
  try {
    const ok = await userStore.refreshPermissions()
    if (ok) {
      ElMessage.success(`权限已刷新（共 ${userStore.permissions.length} 项）`)
    } else {
      ElMessage.error('权限刷新失败，请稍后重试')
    }
  } finally {
    refreshPermLoading.value = false
  }
}

// 修改密码表单
const passwordFormRef = ref(null)
const passwordLoading = ref(false)
const passwordForm = reactive({
  oldPassword: '',
  newPassword: '',
  confirmPassword: ''
})

// 退出登录状态
const logoutLoading = ref(false)
const switchLoading = ref(false)

// 校验：确认密码必须与新密码一致
const validateConfirmPassword = (rule, value, callback) => {
  if (value !== passwordForm.newPassword) {
    callback(new Error('两次输入的密码不一致'))
  } else {
    callback()
  }
}

const passwordRules = {
  oldPassword: [{ required: true, message: '请输入旧密码', trigger: 'blur' }],
  newPassword: [
    { required: true, message: '请输入新密码', trigger: 'blur' },
    { min: 6, max: 30, message: '密码长度必须在6-30之间', trigger: 'blur' }
  ],
  confirmPassword: [
    { required: true, message: '请再次输入新密码', trigger: 'blur' },
    { validator: validateConfirmPassword, trigger: 'blur' }
  ]
}

// 页面加载时获取个人信息
onMounted(() => {
  fetchProfile()
})

// 获取个人信息
async function fetchProfile() {
  try {
    const res = await request.get('/user/profile')
    if (res.code === 200 && res.data) {
      Object.assign(profile, res.data)
    } else {
      ElMessage.error(res.message || '获取个人信息失败')
    }
  } catch (e) {
    ElMessage.error('网络异常，请稍后重试')
  }
}

// 修改密码
async function handleUpdatePassword() {
  if (!passwordFormRef.value) return
  await passwordFormRef.value.validate(async (valid) => {
    if (!valid) return
    passwordLoading.value = true
    try {
      const res = await request.put('/user/password', {
        oldPassword: passwordForm.oldPassword,
        newPassword: passwordForm.newPassword
      })
      if (res.code === 200) {
        ElMessage.success('密码修改成功，请重新登录')
        passwordForm.oldPassword = ''
        passwordForm.newPassword = ''
        passwordForm.confirmPassword = ''
        // 显式清除强制改密标志：logout 会清理，这里兜底防止守卫把用户再次拦回改密页
        sessionStorage.removeItem('must_change_password')
        userStore.logout()
        sessionStorage.removeItem('access_token')
        sessionStorage.removeItem('refresh_token')
        router.push('/login')
      } else {
        ElMessage.error(res.message || '修改密码失败')
      }
    } catch (e) {
      ElMessage.error('修改密码请求失败，请稍后重试')
    } finally {
      passwordLoading.value = false
    }
  })
}

// 切换账号：清除本地状态并跳转登录页
async function handleSwitchAccount() {
  switchLoading.value = true
  try {
    const token = sessionStorage.getItem('access_token')
    if (token) {
      // 调用后端退出接口，清理当前账户会话，释放设备名额
      await request.post('/auth/logout', null, {
        headers: { Authorization: `Bearer ${token}` }
      })
    }
    // 无论后端是否成功，都清除前端状态并跳转登录页
    userStore.logout()
    sessionStorage.removeItem('access_token')
    sessionStorage.removeItem('refresh_token')
    ElMessage.success('已切换账号，请登录新账户')
    router.push('/login')
  } catch (e) {
    // 后端退出失败也强制清除前端状态，但可能残留会话，需要用户重新登录时处理
    userStore.logout()
    sessionStorage.removeItem('access_token')
    sessionStorage.removeItem('refresh_token')
    router.push('/login')
  } finally {
    switchLoading.value = false
  }
}

// 退出登录
async function handleLogout() {
  try {
    await ElMessageBox.confirm('确定要退出登录吗？', '退出确认', { type: 'warning' })
  } catch {
    return
  }
  logoutLoading.value = true
  try {
    const token = sessionStorage.getItem('access_token')
    if (token) {
      await request.post('/auth/logout', null, {
        headers: { Authorization: `Bearer ${token}` }
      })
    }
    // 无论后端是否成功，前端都清理本地状态
    userStore.logout()
    sessionStorage.removeItem('access_token')
    sessionStorage.removeItem('refresh_token')
    ElMessage.success('已退出登录')
    router.push('/login')
  } catch (e) {
    // 后端退出失败也强制清除本地状态
    userStore.logout()
    sessionStorage.removeItem('access_token')
    sessionStorage.removeItem('refresh_token')
    router.push('/login')
  } finally {
    logoutLoading.value = false
  }
}
</script>

<style scoped>
.user-center {
  padding: 16px;
  max-width: 800px;
}
.profile-card {
  margin-bottom: 16px;
}
.password-card {
  margin-bottom: 16px;
}
.logout-card {
  margin-bottom: 16px;
}
.account-actions {
  display: flex;
  gap: 12px;
}
.profile-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.force-change-alert {
  margin-bottom: 12px;
}
.txn-in { color: #27ae60; }
.txn-out { color: #e67e22; }
</style>