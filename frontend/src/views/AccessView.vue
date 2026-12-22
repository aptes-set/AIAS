<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <button type="button" class="back-link" @click="$router.push('/settings')">
          <el-icon><ArrowLeft /></el-icon> 设置
        </button>
        <h1 class="page-title">访问管理</h1>
        <p class="page-sub">账户和角色列表。</p>
      </div>
      <div class="page-head__actions">
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      </div>
    </header>

    <section class="surface surface-pad">
      <div class="filter-tabs" role="tablist">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          type="button"
          class="filter-tab"
          :class="{ 'is-active': tabKey === tab.key }"
          @click="tabKey = tab.key"
        >
          {{ tab.label }}
        </button>
      </div>

      <div v-if="error" class="inline-error" role="alert" data-test="access-error">
        <span>{{ error }}</span>
        <el-button link type="primary" @click="load">重试</el-button>
      </div>
      <div v-if="loading" class="skeleton-list">
        <div v-for="i in 4" :key="i" class="skeleton-row"></div>
      </div>

      <template v-else-if="!error && tabKey === 'users'">
        <el-table :data="users" style="width: 100%" row-key="id" empty-text="暂无用户">
          <el-table-column prop="username" label="用户名" min-width="180" />
          <el-table-column prop="status" label="状态" width="100">
            <template #default="{ row }">
              <span class="status" :class="row.status === 1 ? 'status--done' : 'status--stopped'">
                <i class="status__dot"></i>{{ row.status === 1 ? '启用' : '停用' }}
              </span>
            </template>
          </el-table-column>
          <el-table-column prop="lastLoginIp" label="最后登录 IP" width="150" />
          <el-table-column prop="lastLoginTime" label="最后登录" width="160">
            <template #default="{ row }">{{ formatTime(row.lastLoginTime) }}</template>
          </el-table-column>
        </el-table>
      </template>

      <template v-else-if="!error">
        <el-table :data="roles" style="width: 100%" row-key="id" empty-text="暂无角色">
          <el-table-column prop="roleName" label="角色" min-width="180" />
          <el-table-column prop="roleCode" label="代码" width="150" />
          <el-table-column prop="description" label="说明" min-width="220" />
        </el-table>
      </template>
    </section>
  </section>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { ArrowLeft, Refresh } from '@element-plus/icons-vue'
import request from '@/utils/request'
import { formatTime } from '@/utils/taskState'

const tabs = [
  { key: 'users', label: '用户' },
  { key: 'roles', label: '角色' }
]
const tabKey = ref('users')
const users = ref([])
const roles = ref([])
const loading = ref(false)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [u, r] = await Promise.all([
      request.get('/admin/users', { params: { pageNum: 1, pageSize: 100 } }),
      request.get('/admin/roles', { params: { pageNum: 1, pageSize: 100 } })
    ])
    users.value = u.data?.records || []
    roles.value = r.data?.records || []
  } catch (e) {
    error.value = e?.message || '访问管理加载失败'
  } finally {
    loading.value = false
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
.filter-tabs {
  display: inline-flex;
  gap: 2px;
  padding: 3px;
  margin-bottom: 16px;
  border-radius: 9px;
  background: var(--fill);
}
.filter-tab {
  min-height: 30px;
  padding: 0 12px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--text-2);
  font: inherit;
  font-size: 12.5px;
  cursor: pointer;
}
.filter-tab.is-active {
  background: var(--surface);
  color: var(--text);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.06);
}
.inline-error {
  padding: 10px 12px;
  margin-bottom: 12px;
  border: 1px solid rgba(215, 0, 21, 0.18);
  border-radius: 8px;
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12.5px;
}
.skeleton-list { display: flex; flex-direction: column; gap: 10px; }
.skeleton-row { height: 48px; border-radius: 8px; background: var(--fill); animation: pulse 1.4s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.55; } }
</style>
