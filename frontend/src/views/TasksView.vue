<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <p class="page-kicker">工作区</p>
        <h1 class="page-title">任务</h1>
        <p class="page-sub">从授权目标开始，任务会记录推理、证据和报告。</p>
      </div>
      <div class="page-head__actions">
        <el-button :icon="Refresh" :loading="loading" @click="reload">刷新</el-button>
        <el-button type="primary" :icon="MagicStick" @click="$router.push('/ai-scan')">AI 扫描</el-button>
        <el-button :icon="Plus" data-test="task-create-open" @click="openCreate">登记任务</el-button>
      </div>
    </header>

    <section class="surface surface-pad">
      <div class="task-toolbar">
        <div class="filter-tabs" role="tablist" aria-label="任务筛选">
          <button
            v-for="tab in tabs"
            :key="tab.key"
            type="button"
            class="filter-tab"
            :class="{ 'is-active': activeTab === tab.key }"
            role="tab"
            :aria-selected="activeTab === tab.key"
            @click="activeTab = tab.key"
          >
            {{ tab.label }}
            <span v-if="tabCount(tab.key)" class="filter-count">{{ tabCount(tab.key) }}</span>
          </button>
        </div>
        <div class="task-toolbar__right">
          <el-input
            v-model="keyword"
            placeholder="搜索本页的目标或任务 ID"
            clearable
            :prefix-icon="Search"
            style="width: 240px"
          />
        </div>
      </div>

      <!-- N-28②：载态 / 错态 / 空态 / 筛选空 / 列表 五选一（v-if / v-else-if 互斥，不靠 CSS 隐藏）。
           错态下绝不能再渲染"还没有任务"，否则接口报错时用户会以为真的没数据。 -->
      <div v-if="loading" class="skeleton-list" data-test="task-skeleton">
        <div v-for="i in 5" :key="i" class="skeleton-row"></div>
      </div>

      <div v-else-if="error" class="inline-error" role="alert" data-test="task-error">
        <span>{{ error }}</span>
        <el-button link type="primary" data-test="retry" @click="reload">重试</el-button>
      </div>

      <div v-else-if="!total" class="empty-state" data-test="empty-state">
        <span class="empty-state__icon"><el-icon><List /></el-icon></span>
        <p class="empty-state__title">还没有任务，去创建一个</p>
        <p class="empty-state__text">指定授权目标后，任务会记录推理、证据和报告。</p>
        <div class="empty-state__actions">
          <el-button type="primary" @click="openCreate">登记任务</el-button>
        </div>
      </div>

      <div v-else-if="!filtered.length" class="empty-state" data-test="filtered-empty">
        <span class="empty-state__icon"><el-icon><Search /></el-icon></span>
        <p class="empty-state__title">本页没有匹配的任务</p>
        <p class="empty-state__text">换一个筛选条件，或翻到其他页继续查找。</p>
      </div>

      <template v-else>
        <div class="task-table" role="table" aria-label="任务列表" data-test="task-list">
          <div class="task-table__head" role="row">
            <span>任务</span>
            <span>状态</span>
            <span>模式</span>
            <span>更新时间</span>
            <span></span>
          </div>
          <button
            v-for="task in filtered"
            :key="task.taskId"
            type="button"
            class="task-table__row"
            role="row"
            data-test="task-row"
            @click="openTask(task.taskId)"
          >
            <span class="task-main">
              <span class="task-main__title">{{ task.target || '未命名目标' }}</span>
              <span class="task-main__sub">{{ shortId(task.taskId) }}</span>
            </span>
            <span class="status" :class="`status--${stateKind(task.state)}`">
              <i class="status__dot"></i>{{ stateLabel(task.state) }}
            </span>
            <span class="muted">{{ task.mode || 'auto' }}</span>
            <span class="muted">{{ relativeTime(task.updatedAt || task.createdAt) }}</span>
            <span class="task-row-action">
              <el-icon><ArrowRight /></el-icon>
            </span>
          </button>
        </div>

        <footer class="task-pager" data-test="pagination">
          <span class="small">共 {{ total }} 个任务</span>
          <el-pagination
            :current-page="page"
            :page-size="size"
            :page-sizes="[10, 20, 50]"
            :total="total"
            layout="sizes, prev, pager, next"
            background
            @current-change="changePage"
            @size-change="changeSize"
          />
        </footer>
      </template>
    </section>

    <el-dialog
      v-model="createOpen"
      title="登记任务"
      width="700px"
      :close-on-click-modal="false"
      @closed="resetForm"
    >
      <el-form ref="formRef" :model="form" :rules="rules" label-position="top">
        <el-form-item label="授权目标" prop="target">
          <el-input v-model="form.target" placeholder="https://example.com 或 10.0.0.10" autofocus />
          <div class="field-help">只填写你有权测试的目标。</div>
        </el-form-item>
        <TaskAuthorizationFields
          :model-value="form"
          @update:model-value="Object.assign(form, $event)"
        />
        <el-form-item label="测试意图 / 补充说明">
          <el-input
            v-model="form.hint"
            type="textarea"
            :rows="3"
            placeholder="描述要验证什么；这里不替代上面的授权凭证与白名单"
          />
        </el-form-item>
        <el-form-item label="模式">
          <el-radio-group v-model="form.mode">
            <el-radio-button value="auto">自动</el-radio-button>
            <el-radio-button value="guided">引导</el-radio-button>
            <el-radio-button value="deep">深度</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-checkbox v-model="form.readOnly">只读验证，不执行写操作</el-checkbox>
      </el-form>
      <template #footer>
        <el-button @click="createOpen = false">取消</el-button>
        <el-button type="primary" :loading="creating" data-test="task-create-submit" @click="submitCreate">登记任务</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowRight, List, MagicStick, Plus, Refresh, Search } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { createTask, listTasks } from '@/api/tasks'
import { isWaiting, normalizeTaskPage, relativeTime, stateKind, stateLabel } from '@/utils/taskState'
import TaskAuthorizationFields from '@/components/TaskAuthorizationFields.vue'
import {
  authorizationValidationError,
  buildAuthorizationPayload,
  emptyAuthorizationForm,
  splitHostList
} from '@/utils/taskAuthorization'

const SCROLL_KEY = 'aias:tasks:scroll'
const SCROLL_FLAG = 'aias:tasks:restore-scroll'

const route = useRoute()
const router = useRouter()
const tasks = ref([])
const loading = ref(false)
const error = ref('')
const keyword = ref('')
const activeTab = ref('all')
const page = ref(initialNumber(route.query?.page, 1))
const size = ref(initialNumber(route.query?.size, 20))
const total = ref(0)
const createOpen = ref(false)
const creating = ref(false)
const formRef = ref(null)
const form = reactive({
  target: '',
  hint: '',
  mode: 'auto',
  readOnly: false,
  ...emptyAuthorizationForm()
})

function initialNumber(value, fallback) {
  const n = Number(value)
  return Number.isFinite(n) && n > 0 ? n : fallback
}

const rules = {
  target: [{ required: true, message: '请输入授权目标', trigger: 'blur' }],
  authorizationRef: [{ required: true, message: '请填写授权凭证引用（授权书编号、SRC 工单号或众测项目 ID）', trigger: 'blur' }],
  allowHosts: [{
    validator: (_rule, value, callback) => {
      if (!splitHostList(value).length) callback(new Error('请明确填写允许的目标白名单（域名或主机列表）'))
      else callback()
    },
    trigger: 'blur'
  }],
  engagementId: [{
    validator: (_rule, value, callback) => {
      const raw = String(value ?? '').trim()
      if (!raw) return callback()
      const num = Number(raw)
      if (!Number.isInteger(num) || num <= 0) callback(new Error('engagementId 必须是正整数或留空'))
      else callback()
    },
    trigger: 'blur'
  }]
}

const tabs = [
  { key: 'all', label: '全部' },
  { key: 'waiting', label: '等待处理' },
  { key: 'active', label: '进行中' },
  { key: 'done', label: '已完成' }
]

const filtered = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  return tasks.value.filter((task) => {
    if (activeTab.value === 'waiting' && !isWaiting(task.state)) return false
    if (activeTab.value === 'active' && !['created', 'planning', 'running', 'finalizing'].includes(task.state)) return false
    if (activeTab.value === 'done' && !['done', 'stopped', 'failed'].includes(task.state)) return false
    if (!q) return true
    return `${task.target || ''} ${task.taskId || ''}`.toLowerCase().includes(q)
  })
})

function tabCount(key) {
  if (key === 'all') return tasks.value.length
  if (key === 'waiting') return tasks.value.filter((t) => isWaiting(t.state)).length
  if (key === 'active') return tasks.value.filter((t) => ['created', 'planning', 'running', 'finalizing'].includes(t.state)).length
  if (key === 'done') return tasks.value.filter((t) => ['done', 'stopped', 'failed'].includes(t.state)).length
  return 0
}

function shortId(id) {
  return String(id || '').slice(0, 8)
}

function openTask(id) {
  rememberScroll()
  router.push(`/tasks/${id}`)
}

function openCreate() {
  createOpen.value = true
  nextTick(() => formRef.value?.clearValidate?.())
}

function resetForm() {
  form.target = ''
  form.hint = ''
  form.mode = 'auto'
  form.readOnly = false
  Object.assign(form, emptyAuthorizationForm())
}

async function submitCreate() {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return
  const authError = authorizationValidationError(form)
  if (authError) {
    ElMessage.warning(authError)
    return
  }
  creating.value = true
  try {
    const authorization = buildAuthorizationPayload(form)
    const res = await createTask({
      target: form.target.trim(),
      hint: form.hint.trim(),
      mode: form.mode,
      authorizationRef: authorization.authorizationRef,
      engagementId: authorization.engagementId,
      scope: authorization.scope,
      readOnly: form.readOnly
    })
    createOpen.value = false
    ElMessage.success('任务已创建')
    if (res.data?.taskId) router.push(`/tasks/${res.data.taskId}`)
    else reload()
  } catch (e) {
    ElMessage.error(e?.message || '创建失败')
  } finally {
    creating.value = false
  }
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await listTasks({ page: page.value, size: size.value })
    const normalized = normalizeTaskPage(res.data, { page: page.value, size: size.value })
    tasks.value = normalized.items
    total.value = normalized.total
    page.value = normalized.page
    size.value = normalized.size
  } catch (e) {
    tasks.value = []
    total.value = 0
    error.value = e?.message || '任务加载失败，请检查后端服务。'
  } finally {
    loading.value = false
  }
}

function reload() {
  return load()
}

function changePage(next) {
  page.value = initialNumber(next, 1)
  load()
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

function changeSize(next) {
  size.value = initialNumber(next, 20)
  page.value = 1
  load()
}

function rememberScroll() {
  try {
    sessionStorage.setItem(SCROLL_KEY, String(window.scrollY || 0))
    sessionStorage.setItem(SCROLL_FLAG, '1')
  } catch {
    /* 存储不可用时忽略 */
  }
}

function restoreScroll() {
  try {
    if (sessionStorage.getItem(SCROLL_FLAG) !== '1') return
    sessionStorage.removeItem(SCROLL_FLAG)
    const saved = Number(sessionStorage.getItem(SCROLL_KEY))
    if (Number.isFinite(saved) && saved > 0) window.scrollTo({ top: saved })
  } catch {
    /* 存储不可用时忽略 */
  }
}

onMounted(async () => {
  if (route.query?.new === '1') openCreate()
  await load()
  await nextTick()
  restoreScroll()
})

onBeforeUnmount(rememberScroll)
</script>

<style scoped>
.task-toolbar {
  display: flex;
  align-items: center;
  gap: 14px;
  justify-content: space-between;
  margin-bottom: 16px;
  flex-wrap: wrap;
}

.filter-tabs {
  display: flex;
  gap: 2px;
  padding: 3px;
  border-radius: 9px;
  background: var(--fill);
}

.filter-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 30px;
  padding: 0 11px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--text-2);
  font: inherit;
  font-size: 12.5px;
  cursor: pointer;
}

.filter-tab:hover {
  color: var(--text);
}

.filter-tab.is-active {
  background: var(--surface);
  color: var(--text);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.06);
}

.filter-count {
  color: var(--text-3);
  font-size: 11px;
}

.task-toolbar__right {
  display: flex;
  gap: 8px;
}

.task-table__head,
.task-table__row {
  display: grid;
  grid-template-columns: minmax(0, 2fr) 160px 110px 130px 28px;
  gap: 14px;
  align-items: center;
}

.task-table__head {
  min-height: 38px;
  padding: 0 6px;
  border-bottom: 1px solid var(--line);
  color: var(--text-3);
  font-size: 11.5px;
  font-weight: 600;
}

.task-table__row {
  width: 100%;
  min-height: 62px;
  padding: 8px 6px;
  border: 0;
  border-bottom: 1px solid var(--line);
  background: transparent;
  color: var(--text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.task-table__row:hover {
  background: var(--fill);
}

.task-main {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 3px;
}

.task-main__title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13.5px;
  font-weight: 550;
}

.task-main__sub {
  color: var(--text-3);
  font-family: var(--mono);
  font-size: 11px;
}

.task-row-action {
  display: grid;
  place-items: center;
  color: var(--text-3);
}

.task-pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding-top: 16px;
  flex-wrap: wrap;
}

.skeleton-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.skeleton-row {
  height: 52px;
  border-radius: 8px;
  background: var(--fill);
  animation: pulse 1.4s ease-in-out infinite;
}

@keyframes pulse {
  50% { opacity: 0.55; }
}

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

.field-help {
  margin-top: 5px;
  color: var(--text-3);
  font-size: 11.5px;
}

@media (max-width: 760px) {
  .task-table__head,
  .task-table__row {
    grid-template-columns: minmax(0, 1fr) 120px;
  }
  .task-table__head span:nth-child(3),
  .task-table__head span:nth-child(4),
  .task-table__row > :nth-child(3),
  .task-table__row > :nth-child(4) {
    display: none;
  }
  .task-toolbar__right {
    width: 100%;
  }
  .task-toolbar__right :deep(.el-input) {
    width: 100% !important;
  }
  .task-pager {
    justify-content: center;
  }
}
</style>
