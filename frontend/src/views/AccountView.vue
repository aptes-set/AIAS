<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <button type="button" class="back-link" @click="$router.push('/settings')">
          <el-icon><ArrowLeft /></el-icon> 设置
        </button>
        <h1 class="page-title">账户</h1>
        <p class="page-sub">修改密码和查看账户状态。</p>
      </div>
    </header>

    <div v-if="error" class="inline-error" role="alert" data-test="account-error">
      <span>{{ error }}</span>
      <el-button link type="primary" @click="load">重试</el-button>
    </div>

    <div class="grid grid-2" style="align-items: start">
      <section class="surface surface-pad">
        <h2 class="section-title">个人信息</h2>
        <div v-if="loading" class="skeleton-list" data-test="account-loading">
          <div v-for="i in 3" :key="i" class="skeleton-row"></div>
        </div>
        <dl v-else-if="!error" class="fact-list">
          <div><dt>用户名</dt><dd>{{ profile.username || userStore.username || '—' }}</dd></div>
          <div><dt>状态</dt><dd>{{ profile.status === 1 ? '启用' : '—' }}</dd></div>
          <div><dt>最后登录</dt><dd>{{ formatTime(profile.lastLoginTime) }}</dd></div>
        </dl>
      </section>

      <section class="surface surface-pad">
        <h2 class="section-title">修改密码</h2>
        <el-form ref="formRef" :model="form" :rules="rules" label-position="top">
          <el-form-item label="旧密码" prop="oldPassword">
            <el-input v-model="form.oldPassword" type="password" show-password />
          </el-form-item>
          <el-form-item label="新密码" prop="newPassword">
            <el-input v-model="form.newPassword" type="password" show-password />
          </el-form-item>
          <el-form-item label="确认新密码" prop="confirmPassword">
            <el-input v-model="form.confirmPassword" type="password" show-password />
          </el-form-item>
          <el-button type="primary" :loading="saving" @click="submit">保存</el-button>
        </el-form>
      </section>
    </div>
  </section>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ArrowLeft } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import request from '@/utils/request'
import { useUserStore } from '@/store/user'
import { formatTime } from '@/utils/taskState'

const userStore = useUserStore()
const profile = ref({})
const formRef = ref(null)
const saving = ref(false)
const loading = ref(false)
const error = ref('')
const form = reactive({ oldPassword: '', newPassword: '', confirmPassword: '' })

const rules = {
  oldPassword: [{ required: true, message: '请输入旧密码', trigger: 'blur' }],
  newPassword: [
    { required: true, message: '请输入新密码', trigger: 'blur' },
    { min: 8, message: '至少 8 位', trigger: 'blur' }
  ],
  confirmPassword: [
    { required: true, message: '请再次输入新密码', trigger: 'blur' },
    {
      validator: (_r, value, cb) => {
        if (value !== form.newPassword) cb(new Error('两次输入不一致'))
        else cb()
      },
      trigger: 'blur'
    }
  ]
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await request.get('/user/profile')
    profile.value = res.data || {}
  } catch (e) {
    profile.value = {}
    error.value = e?.message || '账户信息加载失败'
  } finally {
    loading.value = false
  }
}

async function submit() {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return
  saving.value = true
  try {
    await request.put('/user/password', {
      oldPassword: form.oldPassword,
      newPassword: form.newPassword
    })
    ElMessage.success('密码已修改')
    form.oldPassword = ''
    form.newPassword = ''
    form.confirmPassword = ''
    sessionStorage.setItem('must_change_password', '0')
  } catch (e) {
    ElMessage.error(e?.message || '修改失败')
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.back-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-bottom: 8px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--text-2);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.fact-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin: 16px 0 0;
}
.fact-list > div {
  display: flex;
  justify-content: space-between;
  gap: 12px;
}
.fact-list dt { color: var(--text-3); font-size: 12px; }
.fact-list dd { margin: 0; color: var(--text); font-size: 12px; }
.inline-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
  padding: 9px 12px;
  border: 1px solid rgba(215, 0, 21, 0.18);
  border-radius: 8px;
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12.5px;
}
.skeleton-list { display: flex; flex-direction: column; gap: 10px; margin-top: 16px; }
.skeleton-row { height: 20px; border-radius: 6px; background: var(--fill); animation: pulse 1.4s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.55; } }
</style>
