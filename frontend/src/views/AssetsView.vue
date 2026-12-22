<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <p class="page-kicker">工作区</p>
        <h1 class="page-title">资产</h1>
        <p class="page-sub">任务发现和手动录入的授权资产。</p>
      </div>
      <div class="page-head__actions">
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
        <el-button type="primary" :icon="Plus" @click="openCreate">新增资产</el-button>
      </div>
    </header>

    <section class="surface surface-pad">
      <div class="toolbar">
        <el-input
          v-model="keyword"
          placeholder="搜索资产名称或地址"
          clearable
          :prefix-icon="Search"
          style="width: 280px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-button @click="search">搜索</el-button>
        <span class="toolbar__count" data-test="asset-count">{{ loading && !loaded ? '…' : error ? '—' : `${total} 个资产` }}</span>
      </div>

      <div v-if="error" class="inline-error" role="alert" data-test="assets-error">
        <span>{{ error }}</span>
        <el-button link type="primary" @click="load">重试</el-button>
      </div>

      <div v-if="loading" class="skeleton-list" data-test="assets-loading">
        <div v-for="i in 5" :key="i" class="skeleton-row"></div>
      </div>
      <div v-else-if="!error && !rows.length" class="empty-state" data-test="assets-empty">
        <span class="empty-state__icon"><el-icon><Box /></el-icon></span>
        <p class="empty-state__title">{{ keyword ? '没有匹配的资产' : '还没有资产' }}</p>
        <p class="empty-state__text">{{ keyword ? '换一个关键词试试。' : '新增一个资产，或让任务自动发现。' }}</p>
        <div class="empty-state__actions">
          <el-button v-if="!keyword" type="primary" @click="openCreate">新增资产</el-button>
        </div>
      </div>
      <el-table v-else-if="rows.length" :data="rows" style="width: 100%" row-key="id" @row-click="openDetail">
        <el-table-column prop="assetName" label="资产" min-width="180">
          <template #default="{ row }">
            <div class="cell-main">{{ row.assetName || row.name || '—' }}</div>
            <div class="cell-sub">{{ row.target || row.targetUrl || '' }}</div>
          </template>
        </el-table-column>
        <el-table-column prop="assetType" label="类型" width="100" />
        <el-table-column prop="groupId" label="分组" width="140">
          <template #default="{ row }">{{ groupText(row) }}</template>
        </el-table-column>
        <el-table-column prop="owner" label="负责人" width="120" />
        <el-table-column prop="status" label="状态" width="90">
          <template #default="{ row }">
            <span class="status" :class="statusKind(row.status)">
              <i class="status__dot"></i>{{ statusText(row.status) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column prop="createTime" label="创建时间" width="150">
          <template #default="{ row }">{{ formatTime(row.createTime) }}</template>
        </el-table-column>
        <el-table-column label="" width="50">
          <template #default><el-icon class="muted"><ArrowRight /></el-icon></template>
        </el-table-column>
      </el-table>

      <div v-if="total > pageSize" class="pager">
        <el-pagination
          v-model:current-page="pageNum"
          :page-size="pageSize"
          :total="total"
          layout="prev, pager, next"
          background
          @current-change="load"
        />
      </div>
    </section>

    <el-dialog v-model="createOpen" title="新增资产" width="520px" @closed="reset">
      <el-form ref="formRef" :model="form" :rules="rules" label-position="top">
        <el-form-item label="资产名称" prop="assetName">
          <el-input v-model="form.assetName" placeholder="例如：官网" />
        </el-form-item>
        <el-form-item label="目标地址" prop="target">
          <el-input v-model="form.target" placeholder="example.com 或 10.0.0.10" />
        </el-form-item>
        <el-form-item label="类型">
          <el-radio-group v-model="form.assetType">
            <el-radio-button value="DOMAIN">域名</el-radio-button>
            <el-radio-button value="IP">IP</el-radio-button>
            <el-radio-button value="URL">URL</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="负责人">
          <el-input v-model="form.owner" placeholder="可选" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createOpen = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="submit">新增</el-button>
      </template>
    </el-dialog>

    <div
      v-if="detailRow"
      class="asset-drawer"
      data-test="asset-detail"
      role="dialog"
      aria-modal="true"
      aria-labelledby="asset-detail-title"
      @click.self="closeDetail"
    >
      <aside class="asset-drawer__panel">
        <header class="asset-drawer__head">
          <div>
            <p class="page-kicker">资产详情</p>
            <h2 id="asset-detail-title" class="section-title">{{ detailTitle }}</h2>
          </div>
          <el-button text data-test="asset-detail-close" @click="closeDetail">关闭</el-button>
        </header>
        <dl class="asset-detail-list">
          <div
            v-for="field in detailFields"
            :key="field.key"
            class="asset-detail-list__row"
            :data-test="`asset-detail-${field.key}`"
          >
            <dt>{{ field.label }}</dt>
            <dd>{{ field.value }}</dd>
          </div>
        </dl>
      </aside>
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ArrowRight, Box, Plus, Refresh, Search } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import request from '@/utils/request'
import { formatTime } from '@/utils/taskState'

const rows = ref([])
const total = ref(0)
const pageNum = ref(1)
const pageSize = 20
const keyword = ref('')
const loading = ref(false)
const loaded = ref(false)
const error = ref('')
const createOpen = ref(false)
const creating = ref(false)
const detailRow = ref(null)
const formRef = ref(null)
const form = reactive({ assetName: '', target: '', assetType: 'DOMAIN', owner: '' })
const rules = {
  assetName: [{ required: true, message: '请输入资产名称', trigger: 'blur' }],
  target: [{ required: true, message: '请输入目标地址', trigger: 'blur' }]
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await request.get('/assets', {
      params: { pageNum: pageNum.value, pageSize, keyword: keyword.value || undefined }
    })
    rows.value = res.data?.records || []
    total.value = Number(res.data?.total || 0)
    loaded.value = true
  } catch (e) {
    rows.value = []
    loaded.value = false
    error.value = e?.message || '资产加载失败'
  } finally {
    loading.value = false
  }
}

function search() {
  pageNum.value = 1
  load()
}

function openCreate() {
  createOpen.value = true
}

function reset() {
  form.assetName = ''
  form.target = ''
  form.assetType = 'DOMAIN'
  form.owner = ''
}

async function submit() {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return
  creating.value = true
  try {
    await request.post('/assets', { ...form, status: 1 })
    ElMessage.success('资产已新增')
    createOpen.value = false
    await load()
  } catch (e) {
    ElMessage.error(e?.message || '新增失败')
  } finally {
    creating.value = false
  }
}

function openDetail(row) {
  detailRow.value = row || null
}

function closeDetail() {
  detailRow.value = null
}

function groupText(row) {
  if (row?.groupName) return row.groupName
  return row?.groupId ?? '—'
}

function statusText(value) {
  if (value === 1 || value === '1') return '启用'
  if (value === 0 || value === '0') return '停用'
  if (value === null || value === undefined || value === '') return '—'
  return String(value)
}

function statusKind(value) {
  if (value === 1 || value === '1') return 'status--done'
  if (value === 0 || value === '0') return 'status--stopped'
  return 'status--stopped'
}

/** 详情只展示列表行里真实返回的字段；没有的字段不补值，额外字段按原键名展示。 */
const DETAIL_FIELDS = [
  { key: 'id', label: '资产 ID' },
  { key: 'assetName', label: '资产名称' },
  { key: 'target', label: '目标地址' },
  { key: 'assetType', label: '类型' },
  { key: 'groupId', label: '分组 ID' },
  { key: 'groupName', label: '分组名称' },
  { key: 'owner', label: '负责人' },
  { key: 'status', label: '状态' },
  { key: 'companyId', label: '归属公司 ID' },
  { key: 'companySource', label: '归属来源' },
  { key: 'userId', label: '所属用户 ID' },
  { key: 'deleted', label: '删除标记' },
  { key: 'createTime', label: '创建时间' },
  { key: 'updateTime', label: '更新时间' }
]

function formatValue(key, value) {
  if (key === 'status') return statusText(value)
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'object') {
    try {
      return JSON.stringify(value)
    } catch {
      return String(value)
    }
  }
  return String(value)
}

const detailTitle = computed(() => detailRow.value?.assetName || detailRow.value?.target || '资产详情')
const detailFields = computed(() => {
  const row = detailRow.value
  if (!row || typeof row !== 'object') return []
  const seen = new Set()
  const fields = []
  for (const item of DETAIL_FIELDS) {
    if (!Object.prototype.hasOwnProperty.call(row, item.key)) continue
    seen.add(item.key)
    fields.push({ key: item.key, label: item.label, value: formatValue(item.key, row[item.key]) })
  }
  for (const [key, value] of Object.entries(row)) {
    if (seen.has(key)) continue
    fields.push({ key, label: key, value: formatValue(key, value) })
  }
  return fields
})

onMounted(load)
</script>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}
.toolbar__count {
  margin-left: auto;
  color: var(--text-3);
  font-size: 12px;
}
.cell-main {
  color: var(--text);
  font-size: 13px;
  font-weight: 550;
}
.cell-sub {
  margin-top: 2px;
  color: var(--text-3);
  font-size: 11px;
}
.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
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
.skeleton-row { height: 50px; border-radius: 8px; background: var(--fill); animation: pulse 1.4s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.55; } }
:deep(.el-table__row) { cursor: pointer; }
.asset-drawer {
  position: fixed;
  inset: 0;
  z-index: 2000;
  display: flex;
  justify-content: flex-end;
  background: rgba(0, 0, 0, 0.32);
}
.asset-drawer__panel {
  width: min(460px, 100%);
  height: 100%;
  overflow: auto;
  padding: 22px 24px;
  background: var(--surface, #fff);
  border-left: 1px solid var(--line);
  box-shadow: -12px 0 32px rgba(0, 0, 0, 0.12);
}
.asset-drawer__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 18px;
}
.asset-detail-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin: 0;
}
.asset-detail-list__row {
  display: grid;
  grid-template-columns: 120px minmax(0, 1fr);
  gap: 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line);
}
.asset-detail-list__row dt {
  color: var(--text-3);
  font-size: 12px;
}
.asset-detail-list__row dd {
  margin: 0;
  color: var(--text);
  font-size: 12.5px;
  word-break: break-word;
  white-space: pre-wrap;
}
</style>
