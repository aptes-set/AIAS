<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <p class="page-kicker">工作区</p>
        <h1 class="page-title">AI 扫描</h1>
        <p class="page-sub">创建扫描任务并查看执行进度。</p>
      </div>
      <div class="page-head__actions">
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      </div>
    </header>

    <div class="scan-layout">
      <section class="surface surface-pad">
        <h2 class="section-title">新建扫描</h2>
        <p class="section-sub">目标必须是 http(s) 地址，且你有权测试。</p>
        <el-form ref="formRef" :model="form" :rules="rules" label-position="top" class="scan-form">
          <el-form-item label="目标" prop="target">
            <el-input v-model="form.target" placeholder="https://example.com" />
          </el-form-item>
          <TaskAuthorizationFields
            :model-value="form"
            @update:model-value="Object.assign(form, $event)"
          />
          <el-form-item label="测试意图 / 提示（可选）">
            <el-input v-model="form.hint" type="textarea" :rows="2" placeholder="例如：只测试 /api，不碰支付" />
          </el-form-item>
          <el-button type="primary" class="scan-start" :loading="starting" @click="start">开始扫描</el-button>
          <el-button class="scan-start" plain :loading="starting" @click="startLoginOnly">按 URL 人工登录（真实页面）</el-button>
        </el-form>
        <div v-if="submitError" class="inline-error" role="alert" data-test="ai-scan-submit-error">
          <span>{{ submitError }}</span>
        </div>
        <div v-if="submitResult" class="scan-created" role="status" data-test="ai-scan-submit-result">
          <span>
            任务 <span class="mono" data-test="ai-scan-created-id">{{ submitResult.taskId }}</span>
            已创建，状态：<span data-test="ai-scan-created-state">{{ stateLabel(submitResult.state) }}</span>
          </span>
          <el-button link type="primary" data-test="ai-scan-open-task" @click="openTask(submitResult.taskId)">查看任务</el-button>
        </div>
      </section>

      <section class="surface surface-pad">
        <div class="section-head">
          <div>
            <h2 class="section-title">扫描任务</h2>
            <p class="section-sub">最近创建的任务</p>
          </div>
        </div>
        <div v-if="loadError" class="inline-error" data-test="ai-scan-error">
          <span>{{ loadError }}</span>
          <el-button link type="primary" @click="load">重试</el-button>
        </div>
        <div v-if="loading && !tasks.length" class="skeleton-list" data-test="ai-scan-loading">
          <div v-for="i in 4" :key="i" class="skeleton-row"></div>
        </div>
        <div v-else-if="!loadError && !tasks.length" class="empty-state" data-test="ai-scan-empty" style="min-height: 160px">
          <span class="empty-state__icon"><el-icon><MagicStick /></el-icon></span>
          <p class="empty-state__title">还没有 AI 扫描</p>
          <p class="empty-state__text">在左侧填写目标，开始第一次扫描。</p>
        </div>
        <div v-if="eventsError" class="inline-error" role="alert" data-test="ai-scan-events-error">
          <span>{{ eventsError }}</span>
          <el-button link type="primary" @click="poll">重试</el-button>
        </div>
        <button
          v-for="item in tasks"
          :key="item.taskId"
          type="button"
          class="scan-row"
          :class="{ 'is-active': selectedId === item.taskId }"
          @click="select(item)"
        >
          <span class="scan-row__main">
            <strong>{{ item.target || '未命名目标' }}</strong>
            <span>{{ item.taskId }} · {{ item.mode || 'auto' }}</span>
          </span>
          <span class="status" :class="`status--${stateKind(item.state)}`">
            <i class="status__dot"></i>{{ stateLabel(item.state) }}
          </span>
        </button>
      </section>
    </div>

    <section v-if="selectedId" class="surface surface-pad scan-detail">
      <div class="section-head">
        <div>
          <h2 class="section-title">{{ selected?.target || '扫描详情' }}</h2>
          <p class="section-sub">{{ selectedId }} · {{ stateLabel(selected?.state) }}</p>
        </div>
        <div class="section-head__actions">
          <el-button v-if="selected && !isTerminal(selected.state)" plain type="danger" :loading="stopping" @click="stop">停止</el-button>
        </div>
      </div>

      <div v-if="!events.length && !eventsError" class="empty-state" style="min-height: 160px">
        <span class="empty-state__icon"><el-icon><Clock /></el-icon></span>
        <p class="empty-state__title">等待执行事件</p>
        <p class="empty-state__text">任务产生事件后，会显示在这里。</p>
      </div>
      <div v-else class="scan-events">
        <article v-for="event in events.slice(-100)" :key="event.seq" class="scan-event">
          <span class="scan-event__type">{{ event.type }}</span>
          <div class="scan-event__body">
            <p>{{ eventSummary(event) }}</p>
            <span class="small">{{ formatTime(event.createdAt) }}</span>
          </div>
        </article>
      </div>
    </section>
  </section>
</template>

<script setup>
import { onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Clock, MagicStick, Refresh } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { createTask, getTaskEvents, listTasks, startLoginHandoff, stopTask } from '@/api/tasks'
import { formatTime, isTerminal, normalizeTaskPage, parsePayload, stateKind, stateLabel } from '@/utils/taskState'
import TaskAuthorizationFields from '@/components/TaskAuthorizationFields.vue'
import {
  authorizationValidationError,
  buildAuthorizationPayload,
  emptyAuthorizationForm,
  splitHostList
} from '@/utils/taskAuthorization'

const formRef = ref(null)
const form = reactive({ target: '', hint: '', ...emptyAuthorizationForm() })
const rules = {
  target: [{ required: true, message: '请输入目标 URL', trigger: 'blur' }],
  authorizationRef: [{ required: true, message: '请填写授权凭证引用', trigger: 'blur' }],
  allowHosts: [{
    validator: (_rule, value, callback) => {
      if (!splitHostList(value).length) callback(new Error('请明确填写允许的目标白名单'))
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
const router = useRouter()
const tasks = ref([])
const selectedId = ref('')
const selected = ref(null)
const events = ref([])
const loading = ref(false)
const loadError = ref('')
const eventsError = ref('')
const starting = ref(false)
const stopping = ref(false)
const submitError = ref('')
const submitResult = ref(null)
let timer = null

function eventSummary(event) {
  const p = parsePayload(event.payload)
  return p.message || p.text || p.summary || JSON.stringify(p).slice(0, 220)
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const res = await listTasks({ page: 1, size: 50 })
    tasks.value = normalizeTaskPage(res.data, { page: 1, size: 50 }).items
    if (selectedId.value) selected.value = tasks.value.find((t) => t.taskId === selectedId.value) || null
  } catch (e) {
    tasks.value = []
    loadError.value = e?.message || '扫描任务加载失败'
    ElMessage.error(loadError.value)
  } finally {
    loading.value = false
  }
}

async function start() {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return
  const authError = authorizationValidationError(form)
  if (authError) {
    ElMessage.warning(authError)
    return
  }
  starting.value = true
  submitError.value = ''
  submitResult.value = null
  try {
    const authorization = buildAuthorizationPayload(form)
    const res = await createTask({
      target: form.target.trim(),
      hint: form.hint.trim(),
      mode: 'auto',
      authorizationRef: authorization.authorizationRef,
      engagementId: authorization.engagementId,
      scope: authorization.scope
    })
    const created = res?.data || {}
    const taskId = created.taskId || ''
    if (!taskId) throw new Error('任务创建响应缺少 taskId')
    submitResult.value = {
      taskId,
      state: created.state || '',
      target: created.target || form.target.trim(),
      mode: created.mode || 'auto'
    }
    ElMessage.success('任务已创建')
    await load()
    const listed = tasks.value.find((item) => item.taskId === taskId)
    await select(listed || submitResult.value)
  } catch (e) {
    submitError.value = e?.message || '扫描启动失败'
    ElMessage.error(submitError.value)
  } finally {
    starting.value = false
  }
}

async function startLoginOnly() {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return
  const authError = authorizationValidationError(form)
  if (authError) {
    ElMessage.warning(authError)
    return
  }
  starting.value = true
  submitError.value = ''
  submitResult.value = null
  let taskId = ''
  try {
    const target = form.target.trim()
    if (!target) throw new Error('请先填目标 URL（例如 https://id.example.edu.cn/login）')
    const authorization = buildAuthorizationPayload(form)
    const res = await createTask({
      target,
      hint: '按 URL 探测登录页，人工填写账号/验证码；不执行扫描',
      mode: 'login',
      authorizationRef: authorization.authorizationRef,
      engagementId: authorization.engagementId,
      scope: authorization.scope,
      readOnly: true
    })
    const created = res?.data || {}
    taskId = created.taskId || ''
    if (!taskId) throw new Error('任务创建响应缺少 taskId')
    submitResult.value = {
      taskId,
      state: created.state || '',
      target: created.target || target,
      mode: created.mode || 'login'
    }
    // 真实页面：探测 → 任务转 waiting → 任务详情页弹出人工登录面板
    await startLoginHandoff(taskId, { url: target, settle_ms: 2500 })
    ElMessage.success('登录任务已创建，请在任务详情页完成登录')
    await router.push(`/tasks/${taskId}`)
  } catch (e) {
    submitError.value = e?.message || '登录测试启动失败'
    ElMessage.error(submitError.value)
    if (taskId) await load()
  } finally {
    starting.value = false
  }
}

function openTask(taskId) {
  if (taskId) router.push(`/tasks/${taskId}`)
}

async function select(item) {
  selectedId.value = item.taskId
  selected.value = item
  events.value = []
  eventsError.value = ''
  await poll()
  stopPolling()
  timer = window.setInterval(poll, 2000)
}

async function poll() {
  if (!selectedId.value) return
  try {
    const [taskRes, eventRes] = await Promise.all([
      listTasks({ page: 1, size: 50 }),
      getTaskEvents(selectedId.value, 0)
    ])
    const list = normalizeTaskPage(taskRes.data, { page: 1, size: 50 }).items
    tasks.value = list
    selected.value = list.find((t) => t.taskId === selectedId.value) || selected.value
    events.value = eventRes.data?.events || []
    eventsError.value = ''
    if (selected.value && isTerminal(selected.value.state)) stopPolling()
  } catch (e) {
    eventsError.value = e?.message || '任务执行事件加载失败'
  }
}

async function stop() {
  if (!selectedId.value) return
  stopping.value = true
  try {
    await stopTask(selectedId.value)
    ElMessage.success('已停止任务')
    await poll()
  } catch (e) {
    ElMessage.error(e?.message || '停止失败')
  } finally {
    stopping.value = false
  }
}

function stopPolling() {
  if (timer) window.clearInterval(timer)
  timer = null
}

onMounted(load)
onBeforeUnmount(stopPolling)
</script>

<style scoped>
.scan-layout {
  display: grid;
  grid-template-columns: minmax(0, 0.9fr) minmax(0, 1.1fr);
  gap: 16px;
  align-items: start;
}
.scan-form { margin-top: 18px; }
.inline-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
  padding: 9px 12px;
  border: 1px solid rgba(215, 0, 21, 0.18);
  border-radius: 8px;
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12.5px;
}
.skeleton-list { display: flex; flex-direction: column; gap: 10px; }
.skeleton-row { height: 52px; border-radius: 8px; background: var(--fill); animation: pulse 1.4s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.55; } }
.scan-start { width: 100%; height: 40px; margin-top: 8px; }
.scan-created {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 12px;
  padding: 9px 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--fill);
  color: var(--text-2);
  font-size: 12.5px;
  word-break: break-all;
}
.scan-row {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  min-height: 58px;
  padding: 10px 6px;
  border: 0;
  border-top: 1px solid var(--line);
  background: transparent;
  color: var(--text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.scan-row:hover, .scan-row.is-active { background: var(--fill); }
.scan-row__main { display: flex; flex: 1; min-width: 0; flex-direction: column; gap: 2px; }
.scan-row__main strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 13px; font-weight: 550; }
.scan-row__main span { color: var(--text-3); font-family: var(--mono); font-size: 10.5px; }
.scan-detail { margin-top: 16px; }
.scan-events { display: flex; flex-direction: column; border-top: 1px solid var(--line); }
.scan-event {
  display: grid;
  grid-template-columns: 120px minmax(0, 1fr);
  gap: 12px;
  padding: 10px 4px;
  border-bottom: 1px solid var(--line);
}
.scan-event__type { color: var(--text-3); font-family: var(--mono); font-size: 10.5px; }
.scan-event__body p { margin: 0 0 3px; color: var(--text); font-size: 12.5px; line-height: 1.55; white-space: pre-wrap; word-break: break-word; }
@media (max-width: 900px) {
  .scan-layout { grid-template-columns: 1fr; }
  .scan-event { grid-template-columns: 92px minmax(0, 1fr); }
}
</style>
