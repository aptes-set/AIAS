<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <p class="page-kicker">扫描</p>
        <h1 class="page-title">漏洞</h1>
        <p class="page-sub">扫描结果和人工确认的漏洞台账。等级、状态和关键字都可筛选。</p>
      </div>
      <div class="page-head__actions">
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
        <el-button type="primary" :icon="Plus" data-test="new-vuln" @click="openCreate">新建漏洞</el-button>
      </div>
    </header>

    <section class="surface surface-pad">
      <div class="toolbar">
        <el-input
          v-model="filters.keyword"
          placeholder="漏洞名称或描述"
          clearable
          :prefix-icon="Search"
          style="width: 240px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-select v-model="filters.level" placeholder="等级" clearable style="width: 120px" @change="search">
          <el-option v-for="item in VULN_LEVELS" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <el-select v-model="filters.status" placeholder="状态" clearable style="width: 130px" @change="search">
          <el-option v-for="item in VULN_STATUSES" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <el-button @click="search">筛选</el-button>
        <span class="toolbar__count" data-test="vuln-count">{{ loading && !loaded ? '…' : error ? '—' : `${total} 条漏洞` }}</span>
      </div>

      <div v-if="error" class="inline-error" data-test="vuln-error">
        <span>{{ error }}</span>
        <el-button link type="primary" @click="load">重试</el-button>
      </div>

      <div v-if="loading" class="skeleton-list">
        <div v-for="i in 5" :key="i" class="skeleton-row"></div>
      </div>

      <div v-else-if="!error && !rows.length" class="empty-state" data-test="vuln-empty">
        <span class="empty-state__icon"><el-icon><Warning /></el-icon></span>
        <p class="empty-state__title">{{ hasFilter ? '没有匹配的漏洞' : '还没有漏洞' }}</p>
        <p class="empty-state__text">扫描完成后在详情页「一键入库」，或在这里手工登记。</p>
        <div class="empty-state__actions">
          <el-button type="primary" @click="openCreate">新建漏洞</el-button>
        </div>
      </div>

      <el-table v-else-if="rows.length" :data="rows" style="width: 100%" row-key="id" @row-click="openDetail">
        <el-table-column label="漏洞" min-width="240">
          <template #default="{ row }">
            <div class="cell-main">{{ row.vulnName || '未命名漏洞' }}</div>
            <div class="cell-sub">任务 #{{ row.taskId || '—' }} · 资产 #{{ row.assetId || '—' }}</div>
          </template>
        </el-table-column>
        <el-table-column label="等级" width="100">
          <template #default="{ row }">
            <span class="level" :class="`level--${String(row.level || '').toLowerCase()}`">{{ levelLabel(row.level) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="120">
          <template #default="{ row }">
            <span class="status" :class="`status--${statusKind(row.status)}`">
              <i class="status__dot"></i>{{ statusLabel(row.status) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="发现时间" width="150">
          <template #default="{ row }">{{ formatTime(row.createTime) }}</template>
        </el-table-column>
        <el-table-column label="" width="48">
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

    <el-drawer v-model="drawerOpen" title="漏洞详情" size="560px">
      <template v-if="detail">
        <div class="drawer-head">
          <span class="level" :class="`level--${String(detail.level || '').toLowerCase()}`">{{ levelLabel(detail.level) }}</span>
          <span class="status" :class="`status--${statusKind(detail.status)}`">
            <i class="status__dot"></i>{{ statusLabel(detail.status) }}
          </span>
        </div>
        <h2 class="drawer-title">{{ detail.vulnName || '未命名漏洞' }}</h2>
        <p class="small">任务 #{{ detail.taskId || '—' }} · 资产 #{{ detail.assetId || '—' }}</p>

        <h3 class="subhead">描述</h3>
        <p class="drawer-text">{{ detail.description || '暂无描述' }}</p>

        <h3 class="subhead">证据</h3>
        <pre class="code-block">{{ detail.evidence || '暂无证据' }}</pre>

        <h3 class="subhead">修复建议</h3>
        <p class="drawer-text">{{ detail.fixSuggestion || '暂无修复建议' }}</p>

        <h3 class="subhead">状态流转</h3>
        <div class="row" style="flex-wrap: wrap">
          <el-button
            v-for="item in VULN_STATUSES"
            :key="item.value"
            size="small"
            :type="item.value === detail.status ? 'primary' : 'default'"
            :disabled="item.value === detail.status"
            @click="changeStatus(detail, item.value)"
          >
            {{ item.label }}
          </el-button>
        </div>

        <div class="row" style="margin-top: 24px">
          <el-button size="small" :icon="Edit" @click="openEdit(detail)">编辑</el-button>
          <el-popconfirm title="确认删除这条漏洞？" @confirm="removeVuln(detail)">
            <template #reference>
              <el-button size="small" type="danger" plain>删除</el-button>
            </template>
          </el-popconfirm>
        </div>
      </template>
    </el-drawer>

    <el-dialog v-model="formOpen" :title="form.id ? '编辑漏洞' : '新建漏洞'" width="620px" :close-on-click-modal="false">
      <el-form ref="formRef" :model="form" :rules="rules" label-position="top">
        <el-form-item label="漏洞名称" prop="vulnName">
          <el-input v-model="form.vulnName" placeholder="例如：缺少安全响应头: Content-Security-Policy" />
        </el-form-item>
        <div class="form-grid">
          <el-form-item label="等级" prop="level">
            <el-select v-model="form.level" style="width: 100%">
              <el-option v-for="item in VULN_LEVELS" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
          </el-form-item>
          <el-form-item label="状态" prop="status">
            <el-select v-model="form.status" style="width: 100%">
              <el-option v-for="item in VULN_STATUSES" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
          </el-form-item>
        </div>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" :rows="3" />
        </el-form-item>
        <el-form-item label="证据">
          <el-input v-model="form.evidence" type="textarea" :rows="3" />
        </el-form-item>
        <el-form-item label="修复建议">
          <el-input v-model="form.fixSuggestion" type="textarea" :rows="3" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="formOpen = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitForm">{{ form.id ? '保存' : '创建' }}</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ArrowRight, Edit, Plus, Refresh, Search, Warning } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  VULN_LEVELS,
  VULN_STATUSES,
  createVuln,
  deleteVuln,
  listVulns,
  updateVuln,
  updateVulnStatus
} from '@/api/vuln'
import { formatTime } from '@/utils/taskState'

const rows = ref([])
const total = ref(0)
const pageNum = ref(1)
const pageSize = 20
const loading = ref(false)
const loaded = ref(false)
const error = ref('')
const drawerOpen = ref(false)
const detail = ref(null)
const formOpen = ref(false)
const saving = ref(false)
const formRef = ref(null)

const filters = reactive({ keyword: '', level: '', status: '' })
const form = reactive({
  id: null,
  vulnName: '',
  level: 'MEDIUM',
  status: 'OPEN',
  description: '',
  evidence: '',
  fixSuggestion: ''
})

const rules = {
  vulnName: [{ required: true, message: '请输入漏洞名称', trigger: 'blur' }],
  level: [{ required: true, message: '请选择等级', trigger: 'change' }],
  status: [{ required: true, message: '请选择状态', trigger: 'change' }]
}

const hasFilter = computed(() => Boolean(filters.keyword || filters.level || filters.status))

function levelLabel(value) {
  return VULN_LEVELS.find((item) => item.value === value)?.label || value || '—'
}

function statusLabel(value) {
  return VULN_STATUSES.find((item) => item.value === value)?.label || value || '—'
}

function statusKind(value) {
  return { OPEN: 'waiting', CONFIRMED: 'running', FIXED: 'done', IGNORED: 'stopped' }[value] || 'stopped'
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await listVulns({
      pageNum: pageNum.value,
      pageSize,
      keyword: filters.keyword || undefined,
      level: filters.level || undefined,
      status: filters.status || undefined
    })
    rows.value = res.data?.records || []
    total.value = Number(res.data?.total || 0)
    loaded.value = true
  } catch (e) {
    rows.value = []
    total.value = 0
    loaded.value = false
    error.value = e?.message || '漏洞加载失败'
  } finally {
    loading.value = false
  }
}

function search() {
  pageNum.value = 1
  load()
}

function openDetail(row) {
  detail.value = row
  drawerOpen.value = true
}

function resetForm(source = null) {
  form.id = source?.id ?? null
  form.vulnName = source?.vulnName || ''
  form.level = source?.level || 'MEDIUM'
  form.status = source?.status || 'OPEN'
  form.description = source?.description || ''
  form.evidence = source?.evidence || ''
  form.fixSuggestion = source?.fixSuggestion || ''
}

function openCreate() {
  resetForm(null)
  formOpen.value = true
}

function openEdit(source) {
  resetForm(source)
  formOpen.value = true
}

async function submitForm() {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return
  saving.value = true
  try {
    const payload = {
      vulnName: form.vulnName.trim(),
      level: form.level,
      status: form.status,
      description: form.description,
      evidence: form.evidence,
      fixSuggestion: form.fixSuggestion
    }
    if (form.id) await updateVuln({ ...payload, id: form.id })
    else await createVuln(payload)
    ElMessage.success(form.id ? '漏洞已更新' : '漏洞已创建')
    formOpen.value = false
    await load()
  } catch (e) {
    ElMessage.error(e?.message || '保存失败')
  } finally {
    saving.value = false
  }
}

async function changeStatus(row, status) {
  try {
    await updateVulnStatus(row.id, status)
    row.status = status
    if (detail.value?.id === row.id) detail.value.status = status
    ElMessage.success('状态已更新')
    await load()
  } catch (e) {
    ElMessage.error(e?.message || '状态更新失败')
  }
}

async function removeVuln(row) {
  try {
    await deleteVuln(row.id)
    ElMessage.success('漏洞已删除')
    drawerOpen.value = false
    detail.value = null
    await load()
  } catch (e) {
    ElMessage.error(e?.message || '删除失败')
  }
}

onMounted(load)
</script>

<style scoped>
.toolbar { display: flex; align-items: center; gap: 8px; margin-bottom: 14px; flex-wrap: wrap; }
.toolbar__count { margin-left: auto; color: var(--text-3); font-size: 12px; }
.cell-main { color: var(--text); font-size: 13px; font-weight: 550; }
.cell-sub { margin-top: 2px; color: var(--text-3); font-size: 11px; }
.level { display: inline-flex; padding: 2px 7px; border-radius: 5px; font-size: 11px; font-weight: 600; }
.level--critical { background: rgba(215, 0, 21, 0.1); color: var(--red); }
.level--high { background: rgba(178, 80, 0, 0.1); color: var(--orange); }
.level--medium { background: rgba(180, 130, 0, 0.1); color: #8a6100; }
.level--low { background: var(--fill); color: var(--text-2); }
.pager { display: flex; justify-content: flex-end; margin-top: 14px; }
.inline-error {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 12px;
  margin-bottom: 12px;
  border: 1px solid rgba(215, 0, 21, 0.18);
  border-radius: 8px;
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12.5px;
}
.skeleton-list { display: flex; flex-direction: column; gap: 10px; }
.skeleton-row { height: 52px; border-radius: 8px; background: var(--fill); animation: pulse 1.4s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.55; } }
.drawer-head { display: flex; gap: 10px; align-items: center; }
.drawer-title { margin: 14px 0 4px; font-size: 22px; font-weight: 700; letter-spacing: -0.03em; }
.subhead { margin: 22px 0 8px; font-size: 13px; font-weight: 600; }
.drawer-text { margin: 0; color: var(--text-2); font-size: 13px; line-height: 1.7; white-space: pre-wrap; }
.code-block {
  margin: 0;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-2);
  color: var(--text-2);
  font-family: var(--mono);
  font-size: 11px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
:deep(.el-table__row) { cursor: pointer; }
</style>
