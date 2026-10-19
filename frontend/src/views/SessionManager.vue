<template>
  <div class="session-manager">
    <div class="page-header">
      <h2>会话管理</h2>
      <div class="actions">
        <el-button type="primary" @click="openCreate">新建会话</el-button>
        <el-button @click="reload" :loading="loading">刷新</el-button>
      </div>
    </div>

    <el-table :data="rows" v-loading="loading" border>
      <el-table-column prop="sessionId" label="会话 ID" width="180" />
      <el-table-column prop="label" label="标签" width="160" show-overflow-tooltip />
      <el-table-column prop="roleTag" label="角色" width="100">
        <template #default="{ row }">
          <el-tag size="small">{{ row.roleTag || 'anonymous' }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="status" label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="row.status === 'active' ? 'success' : 'info'" size="small">
            {{ row.status || 'active' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="updateTime" label="更新时间" width="180" />
      <el-table-column label="操作" width="280" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="verify(row)">验证</el-button>
          <el-button link type="primary" @click="openUpdate(row)">更新</el-button>
          <el-popconfirm title="确认删除？" @confirm="remove(row)">
            <template #reference>
              <el-button link type="danger">删除</el-button>
            </template>
          </el-popconfirm>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialog.visible" :title="dialog.title" width="560px" @close="resetDialog">
      <el-form :model="dialog.form" label-width="110px">
        <el-form-item label="会话 ID" required>
          <el-input v-model="dialog.form.sessionId" :disabled="dialog.mode === 'edit'" />
        </el-form-item>
        <el-form-item label="标签" required>
          <el-input v-model="dialog.form.label" />
        </el-form-item>
        <el-form-item label="角色">
          <el-select v-model="dialog.form.roleTag" style="width: 100%">
            <el-option label="匿名" value="anonymous" />
            <el-option label="普通用户" value="user" />
            <el-option label="管理员" value="admin" />
            <el-option label="自定义" value="custom" />
          </el-select>
        </el-form-item>
        <el-form-item label="用户名">
          <el-input v-model="dialog.form.username" />
        </el-form-item>
        <el-form-item label="密码">
          <el-input v-model="dialog.form.password" type="password" show-password />
        </el-form-item>
        <el-form-item label="登录 URL">
          <el-input v-model="dialog.form.loginUrl" placeholder="http://target/login" />
        </el-form-item>
        <el-form-item label="自动登录">
          <el-switch v-model="dialog.form.autoLogin" />
        </el-form-item>
        <el-form-item label="Cookies（JSON）">
          <el-input
            v-model="dialog.cookiesText"
            type="textarea"
            :rows="3"
            placeholder='{"sid":"xxx"}'
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="dialog.submitting" @click="submitDialog">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { listSessions, createSession, updateSession, deleteSession, verifySession } from '@/api/session'

const rows = ref([])
const loading = ref(false)

const dialog = reactive({
  visible: false,
  mode: 'create',
  title: '新建会话',
  submitting: false,
  cookiesText: '',
  form: {
    sessionId: '', label: '', roleTag: 'anonymous',
    username: '', password: '', loginUrl: '', autoLogin: false,
  },
})

async function reload() {
  loading.value = true
  try {
    rows.value = await listSessions()
  } catch (e) {
    ElMessage.error(e.message || '加载失败')
  } finally {
    loading.value = false
  }
}

function resetDialog() {
  dialog.form = {
    sessionId: '', label: '', roleTag: 'anonymous',
    username: '', password: '', loginUrl: '', autoLogin: false,
  }
  dialog.cookiesText = ''
  dialog.submitting = false
}

function openCreate() {
  resetDialog()
  dialog.mode = 'create'
  dialog.title = '新建会话'
  dialog.visible = true
}

function openUpdate(row) {
  resetDialog()
  dialog.mode = 'edit'
  dialog.title = `编辑会话 ${row.sessionId}`
  dialog.form = {
    sessionId: row.sessionId,
    label: row.label || '',
    roleTag: row.roleTag || 'anonymous',
    username: '', password: '', loginUrl: '', autoLogin: false,
  }
  dialog.visible = true
}

function parseCookies() {
  const t = dialog.cookiesText.trim()
  if (!t) return {}
  try { return JSON.parse(t) } catch { throw new Error('Cookies 不是合法 JSON') }
}

async function submitDialog() {
  if (!dialog.form.sessionId || !dialog.form.label) {
    ElMessage.warning('会话 ID 和标签必填'); return
  }
  let cookies
  try { cookies = parseCookies() } catch (e) { ElMessage.error(e.message); return }
  dialog.submitting = true
  try {
    const payload = { ...dialog.form, cookies }
    if (dialog.mode === 'create') {
      await createSession(payload)
      ElMessage.success('创建成功')
    } else {
      await updateSession(dialog.form.sessionId, payload)
      ElMessage.success('更新成功')
    }
    dialog.visible = false
    reload()
  } catch (e) {
    ElMessage.error(e.message || '保存失败')
  } finally {
    dialog.submitting = false
  }
}

async function verify(row) {
  try {
    const s = await verifySession(row.sessionId)
    ElMessage.success(`会话状态：${s?.status || 'active'}`)
    reload()
  } catch (e) {
    ElMessage.error(e.message || '验证失败')
  }
}

async function remove(row) {
  try {
    await deleteSession(row.sessionId)
    ElMessage.success('已删除')
    reload()
  } catch (e) {
    ElMessage.error(e.message || '删除失败')
  }
}

onMounted(reload)
</script>

<style scoped>
.session-manager { padding: 20px; }
.page-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; }
.page-header h2 { margin: 0; }
.actions { display: flex; gap: 10px; }
</style>
