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

    <div class="grid grid-2" style="align-items: start">
      <section class="surface surface-pad">
        <h2 class="section-title">个人信息</h2>
        <dl class="fact-list">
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
  try {
    const res = await request.get('/user/profile')
    profile.value = res.data || {}
  } catch {
    profile.value = {}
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
</style>
