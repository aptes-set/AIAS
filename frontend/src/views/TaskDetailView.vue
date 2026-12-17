<template>
  <section v-if="task" class="task-detail" :class="{ 'has-chat-window': chatOpen }">
    <header class="page-head">
      <div class="page-head__main">
        <button type="button" class="back-link" @click="router.push('/tasks')">
          <el-icon><ArrowLeft /></el-icon> 任务
        </button>
        <h1 class="page-title">{{ task.target || '未命名目标' }}</h1>
        <div class="task-detail__meta">
          <span class="status" :class="`status--${stateKind(task.state)}`">
            <i class="status__dot"></i>{{ stateLabel(task.state) }}
          </span>
          <span class="mono">{{ shortId(task.taskId) }}</span>
          <span>{{ task.mode || 'auto' }}</span>
          <span>树版本 {{ treeVersion }}</span>
          <span>发现 {{ findingCount }}</span>
          <span>{{ formatTime(task.createdAt) }}</span>
        </div>
      </div>
      <div class="page-head__actions">
        <el-button class="task-chat-toggle" data-test="chat-toggle" @click="chatOpen = !chatOpen">
          {{ chatOpen ? '收起对话' : '与 AI 对话' }}
        </el-button>
        <el-button :icon="Refresh" :loading="loading" @click="loadAll">刷新</el-button>
        <el-button v-if="task.state === 'stopped'" type="primary" :loading="resuming" @click="resumeStopped">
          恢复任务
        </el-button>
        <el-button v-else-if="isWaiting(task.state) && !showAuth" :loading="resuming" @click="resumeWaiting">
          继续任务
        </el-button>
        <el-button v-if="!isTerminal(task.state)" type="danger" plain :loading="stopping" @click="stop">
          停止任务
        </el-button>
      </div>
    </header>

    <div v-if="error" class="inline-error" role="alert">
      <span>{{ error }}</span>
      <el-button link type="primary" @click="loadAll">重试</el-button>
    </div>

    <AuthPanel
      v-if="showAuth"
      :task-id="taskId"
      :state="task.state"
      :mode="task.mode"
      :target="task.target"
      :preferred-adapter="authAdapterId"
      :handoff="handoffInfo"
      :authz-hint="authzHint"
      data-test="auth-panel"
      @refresh="loadAll"
    />

    <section v-else-if="isWaiting(task.state)" class="waiting-panel surface" data-test="waiting-panel">
      <div class="waiting-panel__main">
        <span class="waiting-panel__icon"><el-icon><Warning /></el-icon></span>
        <div>
          <h2 class="section-title">{{ waiting.title }}</h2>
          <p class="section-sub">{{ waiting.text }}</p>
        </div>
      </div>
      <div class="waiting-panel__actions">
        <el-input v-model="interventionMessage" placeholder="补充说明（可选）" style="width: 260px" />
        <el-button :loading="resuming" @click="resumeWaiting">继续任务</el-button>
      </div>
    </section>

    <div v-if="task.state === 'finalizing'" class="finalizing-bar">
      <span class="status status--running"><i class="status__dot"></i>正在生成报告</span>
      <span class="small">任务已结束推理，正在整理证据和最终报告。</span>
    </div>

    <div class="detail-layout">
      <section class="detail-main surface">
        <div class="detail-tabs" role="tablist" aria-label="任务详情分区">
          <button
            v-for="item in tabs"
            :key="item.key"
            type="button"
            class="detail-tab"
            :class="{ 'is-active': tab === item.key }"
            role="tab"
            :aria-selected="tab === item.key"
            @click="tab = item.key"
          >
            {{ item.label }}
          </button>
        </div>

        <div v-if="tab === 'findings'" class="tab-pane" data-test="findings-pane">
          <div class="row-between">
            <h2 class="section-title">发现与验证级别</h2>
            <span class="small">只有 independent_verified 才代表独立 Verifier 重放通过</span>
          </div>
          <el-alert
            v-if="findingsError"
            type="error"
            :title="findingsError"
            :closable="false"
            style="margin-top: 12px"
          />
          <el-table
            v-loading="findingsLoading"
            :data="findings"
            row-key="id"
            style="width: 100%; margin-top: 14px"
            empty-text="暂无发现"
          >
            <el-table-column prop="title" label="标题" min-width="220" show-overflow-tooltip />
            <el-table-column prop="severity" label="严重级" width="92" />
            <el-table-column prop="status" label="状态" width="100" />
            <el-table-column label="验证级别" width="180">
              <template #default="{ row }">
                <span
                  class="verification-badge"
                  :class="`verification-badge--${verificationLevelOf(row)}`"
                >
                  {{ verificationLabel(verificationLevelOf(row)) }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="证据引用" min-width="180">
              <template #default="{ row }">
                <span class="mono">{{ row.verification_evidence_ref || '暂无引用' }}</span>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <div v-if="tab === 'overview'" class="tab-pane">
          <div class="overview-grid" data-test="task-facts">
            <div class="overview-fact">
              <span class="overview-fact__label">目标</span>
              <span class="overview-fact__value">{{ task.target || '目标字段缺失' }}</span>
            </div>
            <div class="overview-fact">
              <span class="overview-fact__label">状态</span>
              <span class="overview-fact__value">{{ stateLabel(task.state) }}</span>
            </div>
            <div class="overview-fact">
              <span class="overview-fact__label">模式</span>
              <span class="overview-fact__value">{{ task.mode || 'auto' }}</span>
            </div>
            <div class="overview-fact">
              <span class="overview-fact__label">范围</span>
              <span class="overview-fact__value" :title="scopeText">{{ scopeText }}</span>
            </div>
            <div class="overview-fact">
              <span class="overview-fact__label">树版本</span>
              <span class="overview-fact__value">{{ treeVersion }}</span>
            </div>
            <div class="overview-fact">
              <span class="overview-fact__label">报告类型</span>
              <span class="overview-fact__value">{{ reportKind }}</span>
            </div>
            <div class="overview-fact">
              <span class="overview-fact__label">发现数</span>
              <span class="overview-fact__value">{{ findingCount }}</span>
            </div>
            <div class="overview-fact">
              <span class="overview-fact__label">事件</span>
              <span class="overview-fact__value">{{ events.length }}</span>
            </div>
          </div>

          <div v-if="task.finalizeReason" class="note-line">
            <strong>结束原因</strong>
            <span>{{ task.finalizeReason }}</span>
          </div>

          <section class="intervention" data-test="intervention">
            <div class="row-between">
              <h3 class="subhead">人工干预</h3>
              <span class="small">note / hint 写入事件，pause / resume 走状态机。</span>
            </div>
            <el-input
              v-model="interventionMessage"
              type="textarea"
              :rows="2"
              placeholder="给任务补充说明或提示；不会伪造任务状态"
              data-test="intervention-input"
            />
            <div class="intervention__actions">
              <el-button :loading="intervening" data-test="intervene-note" @click="intervene('note')">发送说明</el-button>
              <el-button :loading="intervening" @click="intervene('hint')">发送提示</el-button>
              <el-button :loading="intervening" @click="intervene('pause')">暂停</el-button>
              <el-button :loading="intervening" @click="intervene('resume')">恢复</el-button>
            </div>
          </section>

          <h3 class="subhead">最近活动</h3>
          <div v-if="!events.length" class="empty-state" style="min-height: 140px">
            <span class="empty-state__icon"><el-icon><Clock /></el-icon></span>
            <p class="empty-state__title">还没有事件</p>
            <p class="empty-state__text">任务开始执行后，推理和动作会按时间显示在这里。</p>
          </div>
          <div v-else class="timeline">
            <div v-for="row in recentEvents" :key="row.key" class="timeline__item" data-test="recent-event">
              <span class="timeline__dot" :class="`is-${row.tone}`"></span>
              <div class="timeline__body">
                <div class="row-between">
                  <strong>{{ row.label }}</strong>
                  <span class="small">{{ row.timeText }}</span>
                </div>
                <p class="small recent-summary" data-test="recent-summary">{{ row.display.summary }}</p>
                <div v-if="row.display.refs.length" class="recent-refs" data-test="recent-refs">
                  <span v-for="ref in row.display.refs" :key="ref" class="mono">{{ ref }}</span>
                </div>
              </div>
            </div>
          </div>
        </div>

        <div v-else-if="tab === 'timeline'" class="tab-pane">
          <TaskTimeline
            :items="timeline"
            :loading="timelineLoading"
            :error="timelineError"
            @retry="loadTimeline"
            @refresh="loadTimeline"
          />
        </div>

        <div v-else-if="tab === 'events'" class="tab-pane">
          <TaskEventStream
            :events="events"
            :state="streamState"
            :loading="eventLoading"
            :error="eventError"
            @retry="retryEvents"
            @refresh="refreshEvents"
          />
        </div>

        <div v-else-if="tab === 'tree'" class="tab-pane">
          <section class="frontier" data-test="frontier-panel">
            <div class="row-between">
              <div>
                <h3 class="section-title">frontier · 待验证队列</h3>
                <p class="section-sub">来自 /frontier 接口，按 score 排序；接口无候选时回落到树里的未完成节点。</p>
              </div>
              <el-button size="small" :loading="frontierLoading" data-test="frontier-refresh" @click="loadFrontier">刷新</el-button>
            </div>
            <div v-if="frontierError" class="inline-error" data-test="frontier-error">
              <span>{{ frontierError }}</span>
              <span class="small">已回落到树里的未完成节点</span>
            </div>
            <ol v-if="frontierRows.length" class="frontier-list" data-test="frontier-list">
              <li v-for="(item, index) in frontierRows" :key="item.id || index" class="frontier-row">
                <span class="frontier-row__rank mono">{{ index + 1 }}</span>
                <div class="frontier-row__main">
                  <strong>{{ item.claim || item.id }}</strong>
                  <span class="small">{{ frontierReason(item) }}</span>
                </div>
                <span class="frontier-row__score mono">{{ frontierScore(item) }}</span>
              </li>
            </ol>
            <div v-else class="empty-state" data-test="frontier-empty" style="min-height: 120px">
              <span class="empty-state__icon"><el-icon><Compass /></el-icon></span>
              <p class="empty-state__title">还没有待验证分支</p>
              <p class="empty-state__text">推理产生假设后，这里会按优先级列出下一步要验证的分支。</p>
            </div>
          </section>
          <TaskTree :graph="treeGraph" />
        </div>

        <div v-else-if="tab === 'decision'" class="tab-pane">
          <DecisionBoard :tree="treeData" :chain="attackChain" :task-id="taskId" />
        </div>

        <div v-else-if="tab === 'attack'" class="tab-pane">
          <AttackChainView :chain="attackChain" :task-id="taskId" />
        </div>

        <div v-else-if="tab === 'evidence'" class="tab-pane">
          <div class="row-between">
            <div>
              <h3 class="section-title">证据</h3>
              <p class="section-sub">来自 /evidence 接口；点击查看来源与载荷。</p>
            </div>
            <el-button size="small" :loading="evidenceLoading" @click="loadEvidence">刷新</el-button>
          </div>
          <div v-if="!evidence.length" class="empty-state" data-test="evidence-empty">
            <span class="empty-state__icon"><el-icon><Collection /></el-icon></span>
            <p class="empty-state__title">还没有证据</p>
            <p class="empty-state__text">确认后的请求、响应、截图和 PoC 会出现在这里。</p>
          </div>
          <div v-else class="evidence-list" data-test="evidence-list">
            <button
              v-for="(item, index) in evidence"
              :key="item.id || index"
              type="button"
              class="evidence-card"
              @click="openEvidence(item, index)"
            >
              <span class="row-between">
                <strong>{{ item.type || `证据 ${index + 1}` }}</strong>
                <span class="mono small">{{ shortId(item.id) }}</span>
              </span>
              <span v-if="item.source" class="small evidence-source mono">{{ item.source }}</span>
              <span class="evidence-summary">{{ item.summary || '（无摘要）' }}</span>
            </button>
          </div>
        </div>

        <div v-else class="tab-pane">
          <TaskReportPanel
            :report="report"
            :loading="reportLoading"
            :error="reportError"
            :task-id="taskId"
            @retry="loadReport"
            @refresh="loadReport"
          />
        </div>
      </section>

      <aside class="detail-side surface surface-pad">
        <h2 class="section-title">任务信息</h2>
        <dl class="fact-list">
          <div><dt>状态</dt><dd>{{ stateLabel(task.state) }}</dd></div>
          <div><dt>模式</dt><dd>{{ task.mode || 'auto' }}</dd></div>
          <div><dt>树版本</dt><dd>{{ treeVersion }}</dd></div>
          <div><dt>报告类型</dt><dd>{{ reportKind }}</dd></div>
          <div><dt>发现数</dt><dd>{{ findingCount }}</dd></div>
          <div><dt>创建</dt><dd>{{ formatTime(task.createdAt) }}</dd></div>
          <div><dt>更新</dt><dd>{{ formatTime(task.updatedAt) }}</dd></div>
          <div><dt>结束</dt><dd>{{ formatTime(task.finishedAt) }}</dd></div>
        </dl>

        <hr class="divider" />
        <h3 class="subhead">范围</h3>
        <p class="scope-text mono">{{ scopeText }}</p>

        <hr class="divider" />
        <div class="row-between">
          <h3 class="subhead">授权信息</h3>
          <el-button size="small" data-test="auth-edit-open" @click="openAuthorizationEdit">补充/修改</el-button>
        </div>
        <dl class="fact-list authorization-summary" data-test="authorization-summary">
          <div><dt>授权凭证</dt><dd data-test="auth-ref-value">{{ task.authorizationRef || '未填写' }}</dd></div>
          <div><dt>授权工单</dt><dd data-test="auth-engagement-value">{{ task.engagementId ?? '未关联' }}</dd></div>
          <div><dt>授权方</dt><dd>{{ authScope.authorizer || '未填写' }}</dd></div>
          <div><dt>白名单</dt><dd data-test="auth-allow-value">{{ authAllowHostsText || '未填写' }}</dd></div>
          <div v-if="authScope.exclude_hosts?.length"><dt>排除项</dt><dd>{{ authScope.exclude_hosts.join(', ') }}</dd></div>
          <div v-if="authScope.authorizer_contact"><dt>联系人</dt><dd>{{ authScope.authorizer_contact }}</dd></div>
          <div v-if="authWindowText"><dt>授权时间窗</dt><dd>{{ authWindowText }}</dd></div>
          <div v-if="authScope.authorization_url"><dt>项目规则</dt><dd class="mono auth-url">{{ authScope.authorization_url }}</dd></div>
          <div v-if="authScope.authorization_notes"><dt>补充规则</dt><dd>{{ authScope.authorization_notes }}</dd></div>
        </dl>
        <p v-if="!authorizationComplete" class="small auth-warning" data-test="authorization-missing">
          授权凭证或允许目标白名单尚未填写完整，AI 可能会在对话里向你询问。
        </p>

        <hr class="divider" />
        <div class="side-actions">
          <el-button @click="copyId">复制任务 ID</el-button>
          <el-button @click="router.push('/tasks')">返回任务列表</el-button>
        </div>
      </aside>
    </div>

    <aside v-if="chatOpen" class="task-chat-window" data-test="task-chat-window" aria-label="与 AI 对话窗口">
      <TaskConversation :task-id="taskId" :live-events="events" @close="chatOpen = false" />
    </aside>

    <EvidenceDrawer
      :open="evidenceDrawerOpen"
      :node="evidenceNode"
      :task-id="taskId"
      :edges="attackChain.edges || []"
      :nodes="evidenceNodes"
      @close="evidenceDrawerOpen = false"
    />

    <el-dialog
      v-model="authDialogOpen"
      title="补充/修改授权信息"
      width="700px"
      :close-on-click-modal="false"
      data-test="authorization-dialog"
    >
      <el-form :model="authForm" label-position="top">
        <TaskAuthorizationFields
          :model-value="authForm"
          @update:model-value="Object.assign(authForm, $event)"
        />
        <el-checkbox v-model="authNotifyAi" data-test="auth-notify-ai">
          保存后通知当前 AI 会话继续（向任务对话发送一条用户消息）
        </el-checkbox>
      </el-form>
      <template #footer>
        <el-button @click="authDialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="authSaving" data-test="auth-save" @click="saveAuthorization">保存授权信息</el-button>
      </template>
    </el-dialog>
  </section>

  <section v-else-if="loading" class="surface surface-pad">
    <div class="skeleton-row"></div>
    <div class="skeleton-row" style="margin-top: 10px"></div>
  </section>

  <section v-else class="surface surface-pad">
    <div class="empty-state">
      <span class="empty-state__icon"><el-icon><Warning /></el-icon></span>
      <p class="empty-state__title">任务不存在或没有权限</p>
      <p class="empty-state__text">{{ error || '请检查任务 ID，或返回任务列表。' }}</p>
      <div class="empty-state__actions">
        <el-button @click="router.push('/tasks')">返回任务列表</el-button>
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft, Clock, Collection, Compass, Refresh, Warning } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  getTask,
  getTaskAttackChain,
  getTaskEvidence,
  getTaskEvents,
  getTaskFindings,
  getTaskFrontier,
  getTaskReport,
  getTaskTimeline,
  getTaskTree,
  resumeTask,
  sendTaskMessage,
  sendTaskIntervention,
  stopTask,
  updateTaskAuthorization
} from '@/api/tasks'
import {
  describeTaskEvent,
  eventLabel,
  eventTone,
  formatTime,
  isTerminal,
  isWaiting,
  parsePayload,
  stateKind,
  stateLabel,
  waitingPrompt
} from '@/utils/taskState'
import { createTaskEventStream } from '@/utils/taskStream'
import { extractAuthzHint } from '@/store/authzHint'
import { toTreeGraph } from '@/utils/taskTree'
import TaskTree from '@/components/TaskTree.vue'
import DecisionBoard from '@/components/DecisionBoard.vue'
import AttackChainView from '@/components/AttackChainView.vue'
import AuthPanel from '@/components/AuthPanel.vue'
import TaskConversation from '@/components/TaskConversation.vue'
import TaskEventStream from '@/components/TaskEventStream.vue'
import TaskTimeline from '@/components/TaskTimeline.vue'
import TaskReportPanel from '@/components/TaskReportPanel.vue'
import EvidenceDrawer from '@/components/EvidenceDrawer.vue'
import TaskAuthorizationFields from '@/components/TaskAuthorizationFields.vue'
import {
  authorizationFormFromTask,
  buildAuthorizationPayload,
  emptyAuthorizationForm,
  hasAuthorizationInfo
} from '@/utils/taskAuthorization'

const AUTH_STATES = ['waiting_login', 'waiting_captcha', 'waiting_credential', 'blocked_biometric']

const route = useRoute()
const router = useRouter()

const task = ref(null)
const events = ref([])
const eventsCursor = ref(0)
const streamState = ref('idle')
const eventLoading = ref(false)
const eventError = ref('')
const timeline = ref([])
const timelineLoading = ref(false)
const timelineError = ref('')
const treeGraph = ref({ nodes: [], edges: [] })
const treeData = ref({})
const frontier = ref([])
const frontierLoading = ref(false)
const frontierError = ref('')
const attackChain = ref({ candidate: [], confirmed: [], dead: [], edges: [] })
const findings = ref([])
const findingsLoading = ref(false)
const findingsError = ref('')
const evidence = ref([])
const evidenceLoading = ref(false)
const report = ref(null)
const reportLoading = ref(false)
const reportError = ref('')
const loading = ref(false)
const stopping = ref(false)
const resuming = ref(false)
const intervening = ref(false)
const error = ref('')
const tab = ref('overview')
const chatOpen = ref(true)
const authDialogOpen = ref(false)
const authSaving = ref(false)
const authNotifyAi = ref(true)
const authForm = reactive(emptyAuthorizationForm())
const interventionMessage = ref('')
const evidenceDrawerOpen = ref(false)
const evidenceNode = ref(null)

let stream = null
let pollTimer = null
let refreshTimer = null
let streamRecoveryTimer = null
let sseFailures = 0

const tabs = [
  { key: 'overview', label: '概览' },
  { key: 'findings', label: '发现' },
  { key: 'timeline', label: '时间线' },
  { key: 'events', label: '事件' },
  { key: 'tree', label: '树' },
  { key: 'decision', label: '决策' },
  { key: 'attack', label: '攻击链' },
  { key: 'evidence', label: '证据' },
  { key: 'report', label: '报告' }
]

const waiting = computed(() => waitingPrompt(task.value?.state))
const taskId = computed(() => String(route.params.taskId || ''))
const showAuth = computed(() => {
  if (!task.value) return false
  if (AUTH_STATES.includes(task.value.state)) return true
  return task.value.mode === 'login' && !isTerminal(task.value.state)
})

/**
 * 人工登录面板应该回到“当前任务正在用的 Adapter”。
 * 事件里的 waiting_login / auth_step / browser_required 都带 adapter_id，
 * 取最后一条即可，避免每次都默认选到列表第一个（例如 AIAS 自身登录）。
 */
const authAdapterId = computed(() => {
  const types = ['waiting_login', 'waiting_captcha', 'auth_step', 'browser_required', 'blocked_biometric']
  for (let index = events.value.length - 1; index >= 0; index -= 1) {
    const event = events.value[index]
    if (!types.includes(event?.type)) continue
    const payload = parsePayload(event.payload)
    if (payload?.adapter_id) return String(payload.adapter_id)
  }
  return ''
})
/**
 * 自由 URL 模式：从最近的 auth_step 事件里取 payload.source = 'url_probe' 的探测结果。
 * adapter 模式的事件没有这个 source，不会互相干扰。
 */
const handoffInfo = computed(() => {
  for (let index = events.value.length - 1; index >= 0; index -= 1) {
    const event = events.value[index]
    if (event?.type !== 'auth_step') continue
    const payload = parsePayload(event.payload)
    if (payload && payload.source === 'url_probe' && payload.session_id) return payload
  }
  return null
})
/**
 * Phase 1.2：越权提示。authz_need_detected 和 decision_frame / tool_route 写在
 * 同一个 task_event 流里，这里从同一个 events 状态取最后一条，交给 AuthPanel 渲染
 * （提示条，不弹窗；「不再提示」的持久化在 AuthPanel 里读 localStorage）。
 */
const authzHint = computed(() => extractAuthzHint(events.value))
const treeVersion = computed(() => task.value?.treeVersion ?? task.value?.tree_version ?? '字段缺失')
const reportKind = computed(() => task.value?.reportKind ?? task.value?.report_kind ?? '字段缺失')
const findingCount = computed(() => {
  const value = task.value?.findingCount ?? task.value?.finding_count
  return Number.isFinite(Number(value)) ? Number(value) : 0
})
const scopeText = computed(() => {
  const scope = task.value?.scope
  if (!scope || (typeof scope === 'object' && !Object.keys(scope).length)) return '范围字段缺失'
  if (Array.isArray(scope.allow_hosts) && scope.allow_hosts.length) return scope.allow_hosts.join(', ')
  if (typeof scope === 'string') return scope
  try {
    return JSON.stringify(scope)
  } catch {
    return '范围字段缺失'
  }
})
const authScope = computed(() => {
  const scope = task.value?.scope
  return scope && typeof scope === 'object' && !Array.isArray(scope) ? scope : {}
})
const authAllowHostsText = computed(() => {
  const hosts = authScope.value.allow_hosts
  return Array.isArray(hosts) ? hosts.join(', ') : String(hosts || '')
})
const authWindowText = computed(() => {
  const start = authScope.value.authorization_window_start
  const end = authScope.value.authorization_window_end
  if (!start && !end) return ''
  return `${formatTime(start)} ~ ${formatTime(end)}`
})
const authorizationComplete = computed(() => hasAuthorizationInfo(task.value || {}))
const recentEvents = computed(() =>
  events.value
    .slice(-8)
    .reverse()
    .map((event, index) => {
      const hasSeq = event?.seq !== null && event?.seq !== undefined && event?.seq !== ''
      const hasId = event?.id !== null && event?.id !== undefined && event?.id !== ''
      return {
        key: `${hasSeq ? event.seq : (hasId ? event.id : index)}-${index}`,
        label: eventLabel(event?.type || event?.event),
        tone: eventTone(event?.type),
        timeText: formatTime(event?.createdAt),
        display: describeTaskEvent(event || {})
      }
    })
)
const nextHypotheses = computed(() =>
  (treeGraph.value?.nodes || []).filter((node) => ['pending', 'running'].includes(node.status))
)
/** frontier 面板：优先用 /frontier 的排序结果，接口空/失败时回落树里的未完成节点。 */
const frontierRows = computed(() => {
  if (frontier.value.length) return frontier.value
  return nextHypotheses.value.map((node) => ({
    id: node.id,
    claim: node.claim || node.id,
    score: node.confidence,
    rank_reason: `confidence=${Number(node.confidence || 0).toFixed(2)} · source=tree`
  }))
})
const evidenceNodes = computed(() => [
  ...(attackChain.value?.candidate || []),
  ...(attackChain.value?.confirmed || []),
  ...(attackChain.value?.dead || [])
])

function shortId(id) {
  return String(id || '').slice(0, 10)
}

function mergeEvents(incoming) {
  const list = (incoming || []).filter((item) => item && item.seq != null)
  if (!list.length) return
  const map = new Map(events.value.map((item) => [item.seq, item]))
  for (const item of list) map.set(item.seq, { ...map.get(item.seq), ...item })
  events.value = [...map.values()].sort((a, b) => Number(a.seq) - Number(b.seq))
  const last = events.value[events.value.length - 1]
  if (last?.seq != null) {
    const nextCursor = Math.max(eventsCursor.value, Number(last.seq) + 1)
    if (nextCursor > eventsCursor.value) {
      eventsCursor.value = nextCursor
      if (stream && typeof stream.advanceTo === 'function') stream.advanceTo(nextCursor)
    }
  }
}

async function loadTask() {
  try {
    const res = await getTask(taskId.value)
    task.value = res?.data || null
    if (!task.value) error.value = '任务不存在或没有权限'
    return task.value
  } catch (e) {
    error.value = e?.message || '任务加载失败'
    return null
  }
}

async function loadEvents(since = eventsCursor.value) {
  eventLoading.value = true
  eventError.value = ''
  try {
    const res = await getTaskEvents(taskId.value, since)
    const data = res?.data || {}
    mergeEvents(data.events || [])
    if (Number.isFinite(Number(data.nextSince))) {
      eventsCursor.value = Math.max(eventsCursor.value, Number(data.nextSince))
    }
    if (data.state && task.value) task.value = { ...task.value, state: data.state }
    return data
  } catch (e) {
    eventError.value = e?.message || '事件加载失败'
    return null
  } finally {
    eventLoading.value = false
  }
}

async function loadTimeline() {
  timelineLoading.value = true
  timelineError.value = ''
  try {
    const res = await getTaskTimeline(taskId.value)
    const data = res?.data
    timeline.value = Array.isArray(data) ? data : Array.isArray(data?.items) ? data.items : []
  } catch (e) {
    timeline.value = []
    timelineError.value = e?.message || '时间线加载失败'
  } finally {
    timelineLoading.value = false
  }
}

async function loadTree() {
  try {
    const res = await getTaskTree(taskId.value)
    treeData.value = res?.data || {}
    treeGraph.value = toTreeGraph(treeData.value)
  } catch {
    treeData.value = {}
    treeGraph.value = { nodes: [], edges: [] }
  }
}

/**
 * P9：frontier（待验证队列）走 /v1/tasks/{id}/frontier。
 * 失败不阻塞页面：提示原因并回落到树里的未完成节点，绝不伪造排序。
 */
async function loadFrontier() {
  frontierLoading.value = true
  frontierError.value = ''
  try {
    const res = await getTaskFrontier(taskId.value)
    const data = res?.data
    frontier.value = Array.isArray(data) ? data : Array.isArray(data?.items) ? data.items : []
  } catch (e) {
    frontier.value = []
    frontierError.value = e?.message || 'frontier 加载失败'
  } finally {
    frontierLoading.value = false
  }
}

function frontierScore(item) {
  const score = Number(item?.score)
  return Number.isFinite(score) ? score.toFixed(3) : '字段缺失'
}

function frontierReason(item) {
  if (item?.rank_reason) return item.rank_reason
  const bits = []
  if (item?.dimension) bits.push(item.dimension)
  if (item?.status) bits.push(item.status)
  if (item?.evidence_ids?.length) bits.push(`${item.evidence_ids.length} 条证据`)
  return bits.join(' · ') || '暂无说明'
}

async function loadAttack() {
  try {
    const res = await getTaskAttackChain(taskId.value)
    attackChain.value = res?.data || { candidate: [], confirmed: [], dead: [], edges: [] }
  } catch {
    attackChain.value = { candidate: [], confirmed: [], dead: [], edges: [] }
  }
}

function verificationLevelOf(row) {
  const level = String(row?.verification_level || row?.verification?.level || '').toLowerCase()
  if (level === 'independent_verified') return 'independent_verified'
  if (level === 'critic_only') return 'critic_only'
  return 'candidate'
}

function verificationLabel(level) {
  if (level === 'independent_verified') return '独立验证'
  if (level === 'critic_only') return '仅 critic 预检'
  return '候选（未验证）'
}

async function loadFindings() {
  findingsLoading.value = true
  findingsError.value = ''
  try {
    const res = await getTaskFindings(taskId.value)
    const data = res?.data
    findings.value = Array.isArray(data) ? data : Array.isArray(data?.items) ? data.items : []
  } catch (e) {
    findings.value = []
    findingsError.value = e?.message || '发现加载失败'
  } finally {
    findingsLoading.value = false
  }
}

async function loadEvidence() {
  evidenceLoading.value = true
  try {
    const res = await getTaskEvidence(taskId.value)
    const data = res?.data
    evidence.value = Array.isArray(data) ? data : Array.isArray(data?.items) ? data.items : []
  } catch {
    evidence.value = []
  } finally {
    evidenceLoading.value = false
  }
}

async function loadReport() {
  reportLoading.value = true
  reportError.value = ''
  try {
    const res = await getTaskReport(taskId.value)
    report.value = res?.data || null
  } catch (e) {
    report.value = null
    reportError.value = e?.message || '报告尚未生成'
  } finally {
    reportLoading.value = false
  }
}

async function loadAll() {
  loading.value = true
  error.value = ''
  await loadTask()
  await loadEvents(eventsCursor.value)
  loading.value = false
  if (task.value && !isTerminal(task.value.state) && !stream) connectStream()
}

function scheduleTaskRefresh() {
  if (refreshTimer) return
  refreshTimer = window.setTimeout(() => {
    refreshTimer = null
    loadTask()
  }, 400)
}

function connectStream() {
  stopStream()
  if (!taskId.value) return
  sseFailures = 0
  streamState.value = 'connecting'
  stream = createTaskEventStream({
    taskId: taskId.value,
    since: eventsCursor.value,
    onOpen() {
      sseFailures = 0
      streamState.value = 'open'
      stopPolling()
    },
    onEvent(event) {
      mergeEvents([event])
      if (event.type === 'state_changed') scheduleTaskRefresh()
    },
    onDone(state) {
      streamState.value = 'done'
      stopPolling()
      stopStream()
      if (state && task.value) task.value = { ...task.value, state }
      loadTask()
      loadEvents(eventsCursor.value)
      if (tab.value === 'report') loadReport()
    },
    onError() {
      sseFailures += 1
      streamState.value = 'retrying'
      if (sseFailures >= 2) startPolling()
    },
    onClose(info) {
      if (info?.reason !== 'retry-limit') return
      // 流自身重试额度用尽后不放弃：页面继续轮询兜底，并定时重新建流恢复 SSE。
      stopStream()
      streamState.value = 'polling'
      if (!pollTimer) startPolling()
      scheduleStreamRecovery()
    }
  })
  stream.start()
}

function clearStreamRecovery() {
  if (streamRecoveryTimer) {
    window.clearTimeout(streamRecoveryTimer)
    streamRecoveryTimer = null
  }
}

function scheduleStreamRecovery() {
  if (streamRecoveryTimer) return
  streamRecoveryTimer = window.setTimeout(() => {
    streamRecoveryTimer = null
    if (!stream && task.value && !isTerminal(task.value.state)) connectStream()
  }, 3000)
}

function stopStream() {
  if (stream) {
    stream.stop()
    stream = null
  }
  clearStreamRecovery()
}

async function pollEventsOnce() {
  const data = await loadEvents(eventsCursor.value)
  if (data?.state && task.value) task.value = { ...task.value, state: data.state }
  if (isTerminal(task.value?.state)) {
    stopPolling()
    stopStream()
    streamState.value = 'done'
  }
}

function startPolling() {
  if (pollTimer) return
  streamState.value = 'polling'
  // 进入兜底时立刻拉一次，不等第一个 3s 周期，避免断线后出现空窗。
  pollEventsOnce()
  pollTimer = window.setInterval(pollEventsOnce, 3000)
}

function stopPolling() {
  if (pollTimer) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

function retryEvents() {
  loadEvents(eventsCursor.value)
  if (!stream) connectStream()
}

function refreshEvents() {
  loadTask()
  loadEvents(eventsCursor.value)
}

async function stop() {
  try {
    await ElMessageBox.confirm('停止后任务会进入 finalizing，并尽量用已有证据生成报告。', '停止任务', {
      confirmButtonText: '停止',
      cancelButtonText: '取消',
      type: 'warning'
    })
  } catch {
    return
  }
  stopping.value = true
  try {
    const res = await stopTask(taskId.value)
    task.value = res?.data || task.value
    ElMessage.success('任务已停止')
  } catch (e) {
    ElMessage.error(e?.message || '停止失败')
  } finally {
    stopping.value = false
  }
}

async function resumeStopped() {
  resuming.value = true
  try {
    const res = await resumeTask(taskId.value, { type: 'user', payload: {} })
    task.value = res?.data || task.value
    ElMessage.success('任务已恢复')
    if (!isTerminal(task.value?.state) && !stream) connectStream()
  } catch (e) {
    ElMessage.error(e?.message || '恢复失败')
  } finally {
    resuming.value = false
  }
}

async function resumeWaiting() {
  resuming.value = true
  try {
    const type = String(task.value?.state || '').replace('waiting_', '') || 'user'
    const res = await resumeTask(taskId.value, {
      type,
      payload: { message: interventionMessage.value.trim() }
    })
    task.value = res?.data || task.value
    interventionMessage.value = ''
    ElMessage.success('已继续任务')
  } catch (e) {
    ElMessage.error(e?.message || '继续失败')
  } finally {
    resuming.value = false
  }
}

async function intervene(action) {
  const message = interventionMessage.value.trim()
  if ((action === 'note' || action === 'hint') && !message) {
    ElMessage.warning('请先输入要提交的内容')
    return
  }
  intervening.value = true
  try {
    const res = await sendTaskIntervention(taskId.value, { action, message })
    if (res?.data?.seq != null) mergeEvents([res.data])
    ElMessage.success('已提交干预')
    interventionMessage.value = ''
    await loadTask()
  } catch (e) {
    ElMessage.error(e?.message || '干预失败')
  } finally {
    intervening.value = false
  }
}

function openEvidence(item, index) {
  const id = item?.id
  evidenceNode.value = {
    id: id || `evidence-${index}`,
    claim: item?.summary || item?.type || `证据 ${index + 1}`,
    dimension: item?.type || 'evidence',
    status: 'evidence',
    confidence: null,
    evidence_ids: id ? [id] : []
  }
  evidenceDrawerOpen.value = true
}

async function copyId() {
  try {
    await navigator.clipboard.writeText(task.value?.taskId || '')
    ElMessage.success('已复制')
  } catch {
    ElMessage.warning('复制失败，请手动选择')
  }
}

function openAuthorizationEdit() {
  Object.assign(authForm, emptyAuthorizationForm(), authorizationFormFromTask(task.value || {}))
  authNotifyAi.value = true
  authDialogOpen.value = true
}

async function saveAuthorization() {
  if (!String(authForm.authorizationRef || '').trim()) {
    ElMessage.warning('请填写授权凭证引用（授权书编号、SRC 工单号或众测项目 ID）')
    return
  }
  const payload = buildAuthorizationPayload(authForm)
  if (!payload.scope.allow_hosts?.length) {
    ElMessage.warning('请明确填写允许的目标白名单（域名或主机列表）')
    return
  }
  const rawEngagement = String(authForm.engagementId ?? '').trim()
  if (rawEngagement && (!Number.isInteger(Number(rawEngagement)) || Number(rawEngagement) <= 0)) {
    ElMessage.warning('授权工单 ID 必须是正整数或留空')
    return
  }
  authSaving.value = true
  try {
    const res = await updateTaskAuthorization(taskId.value, payload)
    if (res.data) task.value = res.data
    let notified = false
    if (authNotifyAi.value) {
      const hosts = payload.scope.allow_hosts.join(', ')
      const message = [
        '我已在任务授权信息中补充/更新授权材料，请重新核对当前授权范围并按授权要求继续。',
        `authorizationRef: ${payload.authorizationRef}`,
        payload.engagementId ? `engagementId: ${payload.engagementId}` : '',
        `允许目标白名单: ${hosts}`,
        payload.scope.exclude_hosts?.length ? `明确排除: ${payload.scope.exclude_hosts.join(', ')}` : '',
        payload.scope.authorizer ? `授权方: ${payload.scope.authorizer}` : '',
        payload.scope.authorizer_contact ? `授权方联系人: ${payload.scope.authorizer_contact}` : '',
        payload.scope.authorization_url ? `授权/项目规则链接: ${payload.scope.authorization_url}` : '',
        payload.scope.authorization_notes ? `授权范围补充说明/项目规则: ${payload.scope.authorization_notes}` : '',
        payload.scope.authorization_window_start || payload.scope.authorization_window_end
          ? `授权时间窗: ${payload.scope.authorization_window_start || '未填'} ~ ${payload.scope.authorization_window_end || '未填'}`
          : '',
        '请用 task_state_get 查看最新任务记录，并按这个授权范围继续。'
      ].filter(Boolean).join('\n')
      try {
        await sendTaskMessage(taskId.value, message)
        notified = true
      } catch {
        ElMessage.warning('授权信息已保存，但通知 AI 对话失败，请手动在对话框中发送一条消息')
      }
    }
    authDialogOpen.value = false
    ElMessage.success(notified ? '授权信息已保存并已通知 AI 会话' : '授权信息已保存')
    await loadAll()
  } catch (e) {
    ElMessage.error(e?.message || '保存授权信息失败')
  } finally {
    authSaving.value = false
  }
}

watch(tab, (value) => {
  if (value === 'findings') loadFindings()
  if (value === 'timeline') loadTimeline()
  if (value === 'tree') {
    loadTree()
    loadFrontier()
  }
  if (value === 'decision') {
    loadTree()
    loadAttack()
  }
  if (value === 'attack') loadAttack()
  if (value === 'evidence') loadEvidence()
  if (value === 'report') loadReport()
})

watch(taskId, (next, prev) => {
  if (!next || next === prev) return
  stopStream()
  stopPolling()
  task.value = null
  events.value = []
  eventsCursor.value = 0
  tab.value = 'overview'
  loadAll()
})

onMounted(async () => {
  await loadAll()
})

onBeforeUnmount(() => {
  stopStream()
  stopPolling()
  if (refreshTimer) window.clearTimeout(refreshTimer)
  refreshTimer = null
})
</script>

<style scoped>
.task-detail__meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 10px;
  color: var(--text-2);
  font-size: 12px;
}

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

.back-link:hover {
  color: var(--text);
}

.waiting-panel {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  padding: 18px 20px;
  margin-bottom: 16px;
  border-color: rgba(178, 80, 0, 0.24);
  background: var(--surface);
}

.waiting-panel__main {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.waiting-panel__icon {
  width: 34px;
  height: 34px;
  display: grid;
  place-items: center;
  flex: none;
  border-radius: 50%;
  background: rgba(178, 80, 0, 0.1);
  color: var(--orange);
}

.waiting-panel__actions {
  display: flex;
  gap: 8px;
  align-items: center;
}

.finalizing-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  margin-bottom: 16px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface);
}

.detail-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 16px;
  align-items: start;
}

.detail-main {
  min-width: 0;
  min-height: 520px;
  overflow: hidden;
}

.detail-tabs {
  display: flex;
  gap: 2px;
  padding: 8px 8px 0;
  border-bottom: 1px solid var(--line);
  overflow-x: auto;
}

.detail-tab {
  flex: none;
  padding: 10px 12px 12px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--text-2);
  font: inherit;
  font-size: 13px;
  cursor: pointer;
}

.detail-tab:hover {
  color: var(--text);
}

.detail-tab.is-active {
  border-bottom-color: var(--blue);
  color: var(--text);
  font-weight: 600;
}

.tab-pane {
  padding: 22px;
}

.overview-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 18px;
}

.overview-fact {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}

.overview-fact__label {
  color: var(--text-3);
  font-size: 11px;
}

.overview-fact__value {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 550;
}

.note-line {
  display: flex;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  font-size: 12.5px;
}

.verification-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  border: 1px solid var(--line);
  color: var(--text-2);
  background: var(--surface-2);
}

.verification-badge--independent_verified {
  color: #1c7c4a;
  border-color: rgba(28, 124, 74, 0.35);
  background: rgba(28, 124, 74, 0.1);
}

.verification-badge--critic_only {
  color: #9a5b00;
  border-color: rgba(154, 91, 0, 0.35);
  background: rgba(154, 91, 0, 0.08);
}

.verification-badge--candidate {
  color: var(--text-3);
}

.subhead {
  margin: 22px 0 10px;
  font-size: 13.5px;
  font-weight: 600;
}

.intervention {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface-2);
}

.intervention .subhead {
  margin: 0;
}

.intervention__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.timeline {
  border-left: 1px solid var(--line);
  margin-left: 6px;
}

.timeline__item {
  display: flex;
  gap: 12px;
  padding: 0 0 18px 16px;
  position: relative;
}

.timeline__dot {
  position: absolute;
  left: -4px;
  top: 3px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--text-3);
}

.timeline__dot.is-done { background: var(--green); }
.timeline__dot.is-failed { background: var(--red); }
.timeline__dot.is-waiting { background: var(--orange); }
.timeline__dot.is-running { background: var(--blue); }

.timeline__body {
  flex: 1;
  min-width: 0;
}

.timeline__body strong {
  font-size: 12.5px;
  font-weight: 600;
}

.recent-summary {
  margin: 4px 0 0;
  color: var(--text-2);
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-wrap: anywhere;
  user-select: text;
}

.recent-refs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
  color: var(--text-3);
  font-size: 11px;
  overflow-wrap: anywhere;
}

.frontier {
  margin-bottom: 16px;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface-2);
}

.frontier .section-title {
  margin: 0;
}

.frontier-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 12px 0 0;
  padding: 0;
  list-style: none;
}

.frontier-row {
  display: grid;
  grid-template-columns: 22px minmax(0, 1fr) 58px;
  align-items: center;
  gap: 10px;
  padding: 9px 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface);
}

.frontier-row__rank {
  color: var(--blue);
  font-size: 11px;
  text-align: center;
}

.frontier-row__main {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
}

.frontier-row__main strong {
  overflow: hidden;
  color: var(--text);
  font-size: 12.5px;
  font-weight: 550;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.frontier-row__main .small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.frontier-row__score {
  color: var(--text-2);
  font-size: 11.5px;
  text-align: right;
}

.evidence-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 14px;
}

.evidence-card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  color: var(--text);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 220ms ease, background-color 220ms ease;
}

.evidence-card:hover {
  border-color: var(--line-strong);
  background: var(--surface);
}

.evidence-card strong {
  font-size: 12.5px;
  font-weight: 600;
}

.evidence-source {
  color: var(--text-3);
  font-size: 10.5px;
  word-break: break-all;
}

.evidence-summary {
  color: var(--text-2);
  font-size: 12px;
  line-height: 1.55;
}

.fact-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin: 16px 0 0;
}

.fact-list > div {
  display: flex;
  justify-content: space-between;
  gap: 12px;
}

.fact-list dt {
  color: var(--text-3);
  font-size: 12px;
}

.fact-list dd {
  margin: 0;
  color: var(--text);
  font-size: 12px;
  text-align: right;
}

.scope-text {
  margin: 0;
  color: var(--text-2);
  font-size: 11px;
  line-height: 1.6;
  word-break: break-word;
}

.side-actions {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.side-actions .el-button {
  margin-left: 0;
}

.inline-error {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 12px;
  margin-bottom: 16px;
  border: 1px solid rgba(215, 0, 21, 0.18);
  border-radius: 8px;
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12.5px;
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

@media (max-width: 1000px) {
  .detail-layout {
    grid-template-columns: 1fr;
  }
  .detail-side {
    order: -1;
  }
  .overview-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .waiting-panel {
    align-items: stretch;
    flex-direction: column;
  }
  .waiting-panel__actions {
    flex-wrap: wrap;
  }
}

@media (max-width: 600px) {
  .overview-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .tab-pane {
    padding: 16px;
  }
  .detail-tabs {
    padding-left: 4px;
  }
  .detail-tab {
    padding: 9px 9px 11px;
    font-size: 12px;
  }
}
.authorization-summary dd {
  overflow-wrap: anywhere;
}

.auth-url {
  font-size: 11px;
  word-break: break-all;
}

.auth-warning {
  margin-top: 8px;
  padding: 7px 9px;
  border: 1px solid color-mix(in srgb, var(--orange) 34%, var(--line));
  border-radius: 7px;
  background: color-mix(in srgb, var(--orange) 6%, var(--surface));
  color: var(--orange);
  line-height: 1.5;
}

.task-chat-toggle {
  border-color: color-mix(in srgb, var(--blue) 30%, var(--line));
}

/* Independent chat window: stays open while the left side shows task
   reasoning/tool events, so dialogue never mixes into the execution trace. */
.task-chat-window {
  position: fixed;
  top: 86px;
  right: 18px;
  bottom: 18px;
  z-index: 1800;
  display: flex;
  width: 390px;
  max-width: calc(100vw - 32px);
  min-height: 0;
}

.task-chat-window > * {
  flex: 1;
  min-height: 0;
}

@media (min-width: 1360px) {
  .task-detail.has-chat-window {
    padding-right: 408px;
  }
}

@media (max-width: 800px) {
  .task-chat-window {
    top: 74px;
    right: 10px;
    bottom: 10px;
    width: min(390px, calc(100vw - 20px));
  }
}
</style>
