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
            <span class="small">AI 结论与独立验证级别分列显示</span>
          </div>
          <div v-if="investigationError" class="inline-error" role="alert" data-test="findings-error" style="margin-top: 12px">
            <span>{{ investigationError }}</span>
            <el-button link type="primary" @click="loadInvestigation">重试</el-button>
          </div>
          <div v-else-if="investigationLoading && !investigationLoaded" class="skeleton-list" data-test="findings-loading" style="margin-top: 12px">
            <div v-for="i in 3" :key="i" class="skeleton-row"></div>
          </div>
          <div v-else-if="!findings.length" class="empty-state" data-test="findings-empty" style="min-height: 140px">
            <span class="empty-state__icon"><el-icon><Collection /></el-icon></span>
            <p class="empty-state__title">暂无发现</p>
            <p class="empty-state__text">任务确认的发现会显示在这里。</p>
          </div>
          <el-table
            v-else
            :data="findings"
            row-key="id"
            style="width: 100%; margin-top: 14px"
          >
            <el-table-column prop="title" label="标题" min-width="220" show-overflow-tooltip />
            <el-table-column label="严重级" width="92">
              <template #default="{ row }">{{ severityLabel(row.severity) }}</template>
            </el-table-column>
            <el-table-column label="状态" width="100">
              <template #default="{ row }">{{ row.status || '未知' }}</template>
            </el-table-column>
            <el-table-column label="AI 结论" width="120">
              <template #default="{ row }">{{ row.ai_verdict || row.status || '未知' }}</template>
            </el-table-column>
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
                <span class="mono">{{ findingEvidenceText(row) }}</span>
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

          <section class="investigation-overview" data-test="investigation-overview">
            <AgentPanel
              :agents="investigation.agents"
              :loading="investigationLoading"
              :error="investigationError"
              @retry="loadInvestigation"
            />
            <hr class="divider" />
            <InvestigationPanel
              :investigation="investigation"
              :loading="investigationLoading"
              :error="investigationError"
              @retry="loadInvestigation"
            />
          </section>

          <section class="intervention" data-test="intervention">
            <div class="row-between">
              <h3 class="subhead">人工干预</h3>
              <span class="small">note / hint 写入事件，pause / resume 走状态机。</span>
            </div>
            <el-input
              v-model="interventionMessage"
              type="textarea"
              :rows="2"
              placeholder="补充说明或提示"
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

        <div v-else-if="tab === 'investigation'" class="tab-pane" data-test="investigation-pane">
          <div class="row-between">
            <div>
              <h2 class="section-title">调查记录</h2>
              <p class="section-sub">来自任务账本的执行单元、工具调用、证据、假设与发现。</p>
            </div>
            <el-button size="small" :loading="investigationLoading" data-test="investigation-refresh" @click="loadInvestigation">刷新</el-button>
          </div>
          <AgentPanel
            :agents="investigation.agents"
            :loading="investigationLoading"
            :error="investigationError"
            @retry="loadInvestigation"
          />
          <hr class="divider" />
          <InvestigationPanel
            :investigation="investigation"
            :loading="investigationLoading"
            :error="investigationError"
            @retry="loadInvestigation"
          />
        </div>

        <div v-else-if="tab === 'evidence'" class="tab-pane">
          <div class="row-between">
            <div>
              <h3 class="section-title">证据</h3>
              <p class="section-sub">来自任务账本；点击查看来源与载荷。</p>
            </div>
            <el-button size="small" :loading="investigationLoading" @click="loadInvestigation">刷新</el-button>
          </div>
          <div v-if="investigationError" class="inline-error" role="alert" data-test="evidence-error">
            <span>{{ investigationError }}</span>
            <el-button link type="primary" @click="loadInvestigation">重试</el-button>
          </div>
          <div v-else-if="investigationLoading && !investigationLoaded" class="skeleton-list" data-test="evidence-loading">
            <div v-for="i in 3" :key="i" class="skeleton-row"></div>
          </div>
          <div v-else-if="!evidence.length" class="empty-state" data-test="evidence-empty">
            <span class="empty-state__icon"><el-icon><Collection /></el-icon></span>
            <p class="empty-state__title">还没有证据</p>
            <p class="empty-state__text">任务记录的工具结果会出现在这里。</p>
          </div>
          <div v-else class="evidence-list" data-test="evidence-list">
            <button
              v-for="(item, index) in evidence"
              :key="item.evidence_id || item.id || index"
              type="button"
              class="evidence-card"
              data-test="evidence-card"
              @click="openEvidence(item, index)"
            >
              <span class="row-between">
                <strong>{{ item.type || `证据 ${index + 1}` }}</strong>
                <span class="mono small">{{ item.evidence_id || item.id || '证据 ID 缺失' }}</span>
              </span>
              <span v-if="item.source" class="small evidence-source mono">来源 {{ item.source }}</span>
              <span v-if="item.agent_id || item.tool_call_id" class="small evidence-source mono">
                {{ item.agent_id ? `执行单元 ${item.agent_id}` : '' }}{{ item.tool_call_id ? ` · 调用 ${item.tool_call_id}` : '' }}
              </span>
              <span class="evidence-summary">{{ item.summary || '（无摘要）' }}</span>
              <span v-if="item.content_sha256" class="small mono">sha256 {{ shortHash(item.content_sha256) }}</span>
              <span class="small">{{ formatTime(item.created_at || item.createdAt) }}</span>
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
          授权凭证或目标信息未填写完整。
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
      :edges="[]"
      :nodes="evidenceNodes"
      :prefetched="evidencePrefetched"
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
        <el-button type="primary" :loading="loading" data-test="task-load-retry" @click="loadAll">重试</el-button>
        <el-button @click="router.push('/tasks')">返回任务列表</el-button>
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft, Clock, Collection, Refresh, Warning } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  getTask,
  getTaskEvents,
  getTaskInvestigation,
  getTaskReport,
  getTaskTimeline,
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
import AgentPanel from '@/components/AgentPanel.vue'
import InvestigationPanel from '@/components/InvestigationPanel.vue'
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
const investigation = ref(emptyInvestigation())
const investigationLoading = ref(false)
const investigationError = ref('')
const investigationLoaded = ref(false)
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
  { key: 'investigation', label: '调查' },
  { key: 'evidence', label: '证据' },
  { key: 'report', label: '报告' }
]

const latestRuntimePause = computed(() => {
  let lastPause = null
  let lastEnd = null
  for (const event of events.value || []) {
    if (event?.type === 'runtime_paused') lastPause = event
    if (event?.type === 'turn_ended') lastEnd = event
  }
  if (!lastPause) return null
  if (lastEnd && Number(lastEnd.seq || 0) > Number(lastPause.seq || 0)) return null
  const payload = parsePayload(lastPause.payload)
  return payload && typeof payload === 'object' ? payload : {}
})
const waiting = computed(() => {
  const base = waitingPrompt(task.value?.state)
  if (task.value?.state !== 'waiting_user' || !latestRuntimePause.value) return base
  const pause = latestRuntimePause.value
  const reason = String(pause.reason || '')
  const detail = String(pause.error || '').trim() || reason || '未知技术错误'
  const llm = reason === 'llm_error' || String(pause.kind || '') === 'llm_error'
  return {
    title: llm ? '任务暂停：模型服务连接失败' : '任务暂停：运行错误',
    text: llm
      ? `已收到你的消息，但当前模型调用失败：${detail}。请检查模型服务/网络后点“继续任务”，这不是在等你补充业务信息。`
      : `等待你补充信息或确认下一步；当前记录：${detail}`,
    action: '重试'
  }
})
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
  if (value !== null && value !== undefined && String(value).trim() !== '' && Number.isFinite(Number(value))) {
    return Number(value)
  }
  return investigationLoaded.value ? findings.value.length : '—'
})
const findings = computed(() => (Array.isArray(investigation.value?.findings) ? investigation.value.findings : []))
const evidence = computed(() => (Array.isArray(investigation.value?.evidence) ? investigation.value.evidence : []))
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
const evidenceNodes = computed(() =>
  evidence.value.map((item, index) => ({
    id: item.evidence_id || item.id || `evidence-${index}`,
    claim: item.summary || item.type || '证据',
    dimension: item.type || 'evidence',
    status: 'evidence',
    evidence_ids: [item.evidence_id || item.id].filter(Boolean)
  }))
)
const evidencePrefetched = computed(() => {
  const map = {}
  for (const item of evidence.value) {
    const id = item?.evidence_id || item?.id
    if (id) map[String(id)] = item
  }
  return map
})

function shortId(id) {
  return String(id || '').slice(0, 10)
}

function shortHash(value) {
  const text = String(value || '')
  return text.length > 16 ? `${text.slice(0, 16)}…` : text
}

function normalizeGraph(raw) {
  let value = raw
  if (typeof value === 'string' && value.trim()) {
    try {
      value = JSON.parse(value)
    } catch {
      value = null
    }
  }
  if (!value || typeof value !== 'object' || Array.isArray(value)) return { nodes: [], edges: [] }
  return {
    nodes: Array.isArray(value.nodes) ? value.nodes.filter((item) => item && typeof item === 'object' && !Array.isArray(item)) : [],
    edges: Array.isArray(value.edges) ? value.edges.filter((item) => item && typeof item === 'object' && !Array.isArray(item)) : []
  }
}

function emptyInvestigation() {
  return {
    task: null,
    agents: [],
    attempts: [],
    evidence: [],
    hypotheses: [],
    findings: [],
    graph: { nodes: [], edges: [] }
  }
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

async function loadInvestigation() {
  investigationLoading.value = true
  investigationError.value = ''
  try {
    const res = await getTaskInvestigation(taskId.value)
    const data = res?.data
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
      throw new Error('调查数据为空或格式异常')
    }
    investigation.value = {
      task: data.task || null,
      agents: Array.isArray(data.agents) ? data.agents : [],
      attempts: Array.isArray(data.attempts) ? data.attempts : [],
      evidence: Array.isArray(data.evidence) ? data.evidence : [],
      hypotheses: Array.isArray(data.hypotheses) ? data.hypotheses : [],
      findings: Array.isArray(data.findings) ? data.findings : [],
      graph: normalizeGraph(data.graph)
    }
    investigationLoaded.value = true
  } catch (e) {
    investigation.value = emptyInvestigation()
    investigationLoaded.value = false
    investigationError.value = e?.message || '调查数据加载失败'
  } finally {
    investigationLoading.value = false
  }
}

function verificationLevelOf(row) {
  const level = String(row?.verification_level || row?.verification?.level || '').toLowerCase()
  if (level === 'independent_verified') return 'independent_verified'
  if (level === 'ai_confirmed') return 'ai_confirmed'
  if (level === 'critic_only') return 'critic_only'
  if (level === 'candidate') return 'candidate'
  return 'unknown'
}

function verificationLabel(level) {
  if (level === 'independent_verified') return '独立验证'
  if (level === 'ai_confirmed') return 'AI 结论（未独立验证）'
  if (level === 'critic_only') return '仅 critic 预检'
  if (level === 'candidate') return '候选（未验证）'
  return '未知'
}

function severityLabel(value) {
  const key = String(value || '').trim().toLowerCase()
  return { critical: '严重', high: '高危', medium: '中危', low: '低危', info: '信息' }[key] || '未知'
}

function findingEvidenceText(row) {
  const ids = evidenceIdList(row?.evidence_ids)
  if (ids.length) return ids.join(', ')
  if (row?.verification_evidence_ref) return String(row.verification_evidence_ref)
  return '暂无引用'
}

function evidenceIdList(value) {
  if (Array.isArray(value)) return value.filter(Boolean).map(String)
  if (typeof value === 'string' && value.trim()) {
    try {
      const parsed = JSON.parse(value)
      if (Array.isArray(parsed)) return parsed.filter(Boolean).map(String)
    } catch {
      return [value]
    }
  }
  return []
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
  try {
    await loadTask()
    await Promise.all([loadInvestigation(), loadEvents(eventsCursor.value)])
  } finally {
    loading.value = false
  }
  if (task.value && !isTerminal(task.value.state) && !stream) connectStream()
}

function scheduleTaskRefresh() {
  if (refreshTimer) return
  refreshTimer = window.setTimeout(() => {
    refreshTimer = null
    loadTask()
  }, 400)
}

let investigationRefreshTimer = null
function scheduleInvestigationRefresh() {
  if (investigationRefreshTimer) return
  investigationRefreshTimer = window.setTimeout(() => {
    investigationRefreshTimer = null
    loadInvestigation()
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
      if (['tool_result', 'finding', 'report'].includes(event.type)) scheduleInvestigationRefresh()
    },
    onDone(state) {
      streamState.value = 'done'
      stopPolling()
      stopStream()
      if (state && task.value) task.value = { ...task.value, state }
      loadTask()
      loadEvents(eventsCursor.value)
      loadInvestigation()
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
  const id = item?.evidence_id || item?.id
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
  if (value === 'timeline') loadTimeline()
  if (['findings', 'investigation', 'evidence'].includes(value)) loadInvestigation()
  if (value === 'report') loadReport()
})

watch(taskId, (next, prev) => {
  if (!next || next === prev) return
  stopStream()
  stopPolling()
  task.value = null
  events.value = []
  eventsCursor.value = 0
  investigation.value = emptyInvestigation()
  investigationError.value = ''
  investigationLoaded.value = false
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
  if (investigationRefreshTimer) window.clearTimeout(investigationRefreshTimer)
  investigationRefreshTimer = null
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
