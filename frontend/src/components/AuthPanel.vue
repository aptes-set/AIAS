<template>
  <section class="auth-panel surface" :class="{ 'is-blocked': showBlocked }"
           :data-handoff="handoff && handoff.session_id ? 'on' : 'off'"
           :data-session-fields="fields.length">
    <header class="auth-panel__head">
      <div class="auth-panel__title">
        <p class="page-kicker">人工登录</p>
        <h2 class="section-title">{{ session?.label || (handoff ? '按 URL 发现的人工登录' : '按站点 Adapter 登录') }}</h2>
        <p class="section-sub">
          {{ handoff
            ? '字段来自真实页面渲染（shadow DOM 也能取到），密码由站点自己的 JS 加密；凭据只留在当前页面内存里。'
            : '字段由 Adapter 声明，不固定用户名密码。凭据只留在当前页面内存里。' }}
        </p>
      </div>
      <div v-if="!handoff" class="auth-panel__actions">
        <el-select
          v-model="adapterId"
          :disabled="loading || submitting"
          placeholder="选择 Adapter"
          class="adapter-select"
          data-test="adapter-select"
          @change="loadChallenge"
        >
          <el-option v-for="item in adapters" :key="item.id" :label="item.label || item.id" :value="item.id" />
        </el-select>
        <el-button :loading="loading" @click="loadChallenge">重新获取</el-button>
      </div>
    </header>

    <div v-if="loginUrl" class="auth-url" data-test="login-url">
      <span class="auth-url__label">登录页</span>
      <a class="auth-url__value mono" :href="loginUrl" target="_blank" rel="noopener noreferrer">{{ loginUrl }}</a>
      <span class="auth-url__actions">
        <el-button size="small" :icon="CopyDocument" @click="copyLoginUrl">复制</el-button>
        <el-button size="small" :icon="Link" @click="openLoginUrl">新窗口打开</el-button>
      </span>
    </div>

    <!-- Phase 1.2：只有事件流里出现 authz_need_detected 才出现这条提示（提示条，不是弹窗）。
         默认只有 1 个登录位；点「加一个对比账号」才长出第二位并收起提示。 -->
    <div v-if="showAuthzHint" class="auth-banner auth-banner--authz" role="status" data-test="authz-hint">
      <div class="auth-banner__main">
        <strong>检测到可能需要验证越权</strong>
        <p data-test="authz-hint-text">检测到可能需要验证越权：{{ authzHintEndpoint }}。要验证"用户 A 能否访问用户 B 的数据"需要两个账号。</p>
        <p v-if="authzHintReason" class="small auth-banner__reason" data-test="authz-hint-reason">{{ authzHintReason }}</p>
      </div>
      <div class="auth-banner__actions">
        <el-button type="primary" data-test="authz-add-compare" @click="addCompareSession">加一个对比账号</el-button>
        <el-button data-test="authz-not-now" @click="snoozeAuthzHint">暂不需要</el-button>
        <el-button text data-test="authz-never" @click="dismissAuthzHintForever">不再提示</el-button>
      </div>
    </div>

    <div v-if="showBlocked" class="auth-banner auth-banner--blocked" role="alert" data-test="biometric-banner">
      <div>
        <strong>该站点要求刷脸验证</strong>
        <p>自动流程不支持刷脸。请改用浏览器接管，在真实窗口中完成验证后任务会继续。</p>
      </div>
      <el-button type="primary" :loading="browserLoading" data-test="open-browser" @click="openBrowser">
        打开浏览器接管
      </el-button>
    </div>

    <div v-if="needsBrowser" class="auth-banner" role="status" data-test="needs-browser">
      <div>
        <strong>该步骤需要在浏览器中完成</strong>
        <p>字段无法可靠识别，不在前端硬猜。请用浏览器窗口继续登录。</p>
      </div>
      <el-button :loading="browserLoading" @click="openBrowser">打开浏览器接管</el-button>
    </div>

    <div v-if="browserSession" class="auth-browser" data-test="browser-session">
      <template v-if="browserSession.mode === 'novnc'">
        <p class="small">已创建 noVNC 会话，可直接在下方操作，或在新标签页打开。</p>
        <a :href="browserSession.url" target="_blank" rel="noopener noreferrer" class="mono">{{ browserSession.url }}</a>
        <iframe :src="browserSession.url" title="浏览器接管（noVNC）" class="auth-browser__frame"></iframe>
      </template>
      <p v-else class="small">
        已在宿主机打开浏览器窗口（会话 {{ browserSession.session_id || '—' }}），请在该窗口中完成登录。
      </p>
    </div>

    <!-- 真实画面兜底：任何形态的验证码/滑块/点选/扫码都不必依赖我猜字段 -->
    <div v-if="!handoff && mode === 'login'" class="auth-banner" role="note">
      <span>这是登录任务：会自动按目标 URL 探测真实登录页（不走本地 adapter）。</span>
      <el-button size="small" type="primary" :loading="loading" @click="autoProbe">
        重新探测真实页面
      </el-button>
    </div>

    <div v-if="handoff" class="auth-banner" role="note" data-test="real-screen-hint">
      <div class="auth-screen__text">
        <p class="auth-screen__title">在真实画面里登录</p>
        <p class="auth-screen__desc">那就是后台浏览器的屏幕。滑块、点选、扫码、人脸、多步，按真人方式处理。</p>
      </div>
    </div>

    <!-- Phase 1.2：会话列表（每个 label 一行）。label 与后端 screen-login-<label> 一一对应，
         多账号（A 看 B 的数据）靠这里各开各的 context，互不覆盖。
         默认 1 位；没有探测会话（adapter 模式）时不占位，只有真的加了对比账号才出现。 -->
    <section v-if="handoff || sessions.length > 1" class="auth-sessions" data-test="session-list">
      <header class="auth-sessions__head">
        <h3 class="auth-sessions__title">登录会话</h3>
        <span class="small" data-test="session-count">{{ sessions.length }}/{{ maxSessionLabels }}</span>
      </header>
      <ul class="auth-sessions__list">
        <li
          v-for="(session, index) in sessions"
          :key="session.label"
          class="auth-session"
          data-test="session-row"
          :data-session-label="session.label"
        >
          <span class="auth-session__name">
            <i class="auth-session__dot" :class="{ 'is-ready': session.cookies > 0 }"></i>
            <span class="mono" data-test="session-label">{{ session.label }}</span>
            <span v-if="session.cookies" class="small auth-session__cookies" data-test="session-cookies">{{ session.cookies }} 个 cookie</span>
          </span>
          <span class="auth-session__actions">
            <el-button
              size="small"
              :loading="session.busy === 'screen'"
              :data-test="index === 0 ? 'open-real-screen' : `open-real-screen-${session.label}`"
              @click="openRealScreen(session.label)"
            >
              打开真实画面
            </el-button>
            <el-button
              size="small"
              :loading="session.busy === 'finish'"
              :data-test="index === 0 ? 'capture-cookies' : `capture-cookies-${session.label}`"
              @click="captureScreenCookies(session.label)"
            >
              我已完成登录
            </el-button>
            <el-button
              size="small"
              text
              type="danger"
              :disabled="sessions.length <= 1 || Boolean(session.busy)"
              :data-test="`session-delete-${session.label}`"
              @click="removeSession(session)"
            >
              删除
            </el-button>
          </span>
        </li>
      </ul>
      <footer class="auth-sessions__foot">
        <el-button
          size="small"
          :disabled="sessions.length >= maxSessionLabels"
          data-test="session-new"
          @click="addSession()"
        >
          + 新建会话
        </el-button>
        <span v-if="sessions.length >= maxSessionLabels" class="small auth-sessions__limit" data-test="session-limit-hint">
          最多 {{ maxSessionLabels }} 个会话，先删除不用的会话
        </span>
        <span v-else class="small">新会话按 primary / secondary 顺序命名</span>
      </footer>
      <!-- N-36 后半：跨任务复用 label（后端 /login-handoff/screens；接口不可用则整块隐藏） -->
      <div v-if="remoteLabels.length" class="auth-sessions__remote" data-test="session-remote">
        <span class="small">其它任务用过：</span>
        <el-select
          size="small"
          class="auth-sessions__remote-select"
          placeholder="选一个 label 复用"
          :loading="remoteLoading"
          data-test="session-remote-select"
          @change="adoptRemoteLabel"
        >
          <el-option
            v-for="item in remoteLabels"
            :key="item.label"
            :label="item.label"
            :value="item.label"
          />
        </el-select>
      </div>
    </section>

    <!-- 2026-12-10 审计 NEW-13：statusMessage 之前只赋值不渲染 —— 点"我已在画面里登录
         完成"成功后界面毫无反馈（用户报的"成功也像没反应"）。状态与错误都必须自己占一行。 -->
    <div v-if="statusMessage" class="auth-banner" role="status" data-test="auth-status">
      <span>{{ statusMessage }}</span>
    </div>

    <div v-if="errorMessage" class="auth-banner" role="alert" data-test="auth-error">
      <span>{{ errorMessage }}</span>
      <el-button v-if="!session" size="small" @click="loadAdapters">重试</el-button>
    </div>

    <div v-if="loading && !session" class="auth-skeleton" data-test="auth-skeleton">
      <div class="skeleton-line"></div>
      <div class="skeleton-line"></div>
    </div>

    <div v-else-if="!session" class="empty-state" data-test="auth-empty">
      <span class="empty-state__icon"><el-icon><Warning /></el-icon></span>
      <p class="empty-state__title">{{ handoff ? '正在探测登录页…' : (adapters.length ? '请选择 Adapter' : '这个任务没有可用的登录 Adapter') }}</p>
      <p class="empty-state__text">没有字段声明时不会硬猜登录表单，可以直接改用浏览器接管。</p>
      <div class="empty-state__actions">
        <el-button :loading="browserLoading" @click="openBrowser">打开浏览器接管</el-button>
      </div>
    </div>

    <div v-else class="auth-body">
      <div class="auth-progress">
        <span class="auth-progress__label" data-test="step-progress">步骤 {{ stepIndex + 1 }}/{{ steps.length }}</span>
        <div class="auth-progress__dots" aria-hidden="true">
          <span
            v-for="(step, index) in steps"
            :key="step.id || index"
            class="auth-progress__dot"
            :class="{ 'is-current': index === stepIndex, 'is-done': index < stepIndex }"
          ></span>
        </div>
        <span class="small">{{ session.step?.title || '填写登录信息' }}</span>
      </div>

      <!-- 自由 URL 模式不再渲染字段表单：环境检测/前端加密/一次性 CSRF 让它天然不可靠。
           登录统一走"打开真实画面"，人做完把 cookie 交给扫描。 -->
      <p v-if="handoff" class="auth-note">
        登录请在真实画面里完成（右侧按钮），登录成功后点「我已在画面里登录完成」。
        这样不经过任何模拟输入，站点的环境检测、加密、CSRF 全部按真人处理。
      </p>
      <!-- 2A/T3：多步登录的第二步字段（邮箱码/图形码/安全问题）由 refresh 自动带出来，
           这里只是把它渲染成可填的表单；不填也行，真实画面始终可用。
           只在"分析器真的给出了字段"时渲染（__analyzed）—— 纯 roles 兜底的账号密码框
           仍然不渲染，避免退回"猜字段再模拟输入"的老路。 -->
      <form v-if="handoff && fields.length && session.__analyzed" class="auth-form"
            data-test="handoff-form" @submit.prevent="submit">
        <label v-for="field in fields" :key="field.key" class="auth-field"
               :data-test="`field-${field.key}`">
          <span class="auth-field__label">
            {{ field.label }}
            <span class="auth-field__orig">{{ field.key }}</span>
            <span v-if="field.required" class="auth-field__req">必填</span>
          </span>
          <el-select v-if="field.type === 'select'" v-model="values[field.key]"
                     :disabled="submitting" data-test="handoff-select">
            <el-option v-for="option in (field.options || [])" :key="option"
                       :label="option" :value="option" />
          </el-select>
          <div v-else-if="field.type === 'captcha'" class="auth-captcha">
            <img v-if="captchaImage" :src="captchaImage" class="auth-captcha__image"
                 alt="验证码" data-test="captcha-image" />
            <span v-else class="auth-captcha__placeholder" data-test="captcha-placeholder">
              {{ captchaLoading ? '加载中…' : '验证码图未加载' }}
            </span>
            <el-button size="small" :loading="captchaLoading" data-test="captcha-refresh"
                       @click="refreshCaptcha(false)">换一张</el-button>
            <el-input v-model="values[field.key]" class="auth-captcha__input"
                      :disabled="submitting" placeholder="看图输入" data-test="captcha-input" />
          </div>
          <el-input v-else v-model="values[field.key]"
                    :type="field.type === 'password' ? 'password' : 'text'"
                    :disabled="submitting" :show-password="field.type === 'password'"
                    autocomplete="off" />
        </label>
        <div class="auth-form__actions">
          <span class="small" data-test="handoff-step">
            第 {{ session.__step || 1 }} 步
          </span>
          <el-button type="primary" native-type="submit" :loading="submitting"
                     data-test="handoff-submit">提交</el-button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { CopyDocument, Link, Warning } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {createTaskAuthChallenge, getTaskAuthAdapters, openTaskBrowser, refreshTaskAuthCaptcha, sendTaskAuthCode, submitTaskAuth, answerLoginHandoff, startLoginHandoff, refreshLoginHandoff, grabLoginHandoffCaptcha, showLoginHandoffScreen, fetchLoginHandoffScreenCookies, finishLoginHandoff, closeLoginHandoffScreen, fetchLoginHandoffScreens } from '@/api/tasks'
import { dismissAuthzHint, readAuthzHintDismissed } from '@/store/authzHint'

const props = defineProps({
  taskId: { type: String, required: true },
  state: { type: String, default: '' },
  mode: { type: String, default: '' },
  target: { type: String, default: '' },
  // 任务当前正在用的 Adapter（来自 waiting_login/auth_step 事件），优先于列表第一个
  preferredAdapter: { type: String, default: '' },
  // 自由 URL 模式：来自 auth_step 事件（payload.source = 'url_probe'）
  // 结构见 app/routers/runtime.py 的 login-handoff 返回
  handoff: { type: Object, default: null },
  // Phase 1.2：来自事件流最后一条 authz_need_detected（TaskDetailView 用
  // store/authzHint.js 的 extractAuthzHint 从同一个 events 状态里取）。
  authzHint: { type: Object, default: null }
})
const emit = defineEmits(['refresh'])

/** 后端 helper 的 AUTH_HELPER_MAX_LABELS 默认 4：超过就只报错，所以这里的上限对齐。 */
const MAX_SESSION_LABELS = 4
/** 新会话的默认 label 顺序（后端 sessionId = screen-login-<label>）。 */
const SESSION_LABEL_ORDER = ['primary', 'secondary', 'tertiary', 'quaternary']

const sessions = ref([])
const maxSessionLabels = MAX_SESSION_LABELS
const authzHintDismissed = ref(readAuthzHintDismissed())
const authzHintSnoozed = ref(false)

const adapters = ref([])
const adapterId = ref('')
const session = ref(null)
const values = reactive({})
const loading = ref(false)
const submitting = ref(false)
const sendingCode = ref(false)
const captchaLoading = ref(false)
const screenLoading = ref(false)
const cookieLoading = ref(false)
const browserLoading = ref(false)
const browserSession = ref(null)
const errorMessage = ref('')
const lastOutcome = ref('')
const statusMessage = ref('')
const blockedBiometric = ref(false)
const needsBrowser = ref(false)
const cooldown = ref(0)
let cooldownTimer = null

watch(() => props.handoff, (info) => {
  if (!info || !info.session_id) return
  // 自由 URL 优先于 adapter：清掉 adapter 选择，避免两套数据混在一起
  adapterId.value = ''
  ensureSessions(info.label)
  applyHandoff(info)
}, { immediate: true })

/** 真实画面地址：滑块、点选、扫码、人脸、任何形态的验证码都在这里亲手做。 */
const vncUrl = computed(() => {
  if (typeof window === 'undefined') return ''
  const host = window.location.hostname || 'localhost'
  // noVNC 是纯 HTTP（websockify 没配 TLS）。跟着主站用 https 会直接
  // PR_END_OF_FILE_ERROR（用户实测：连接被重置）。
  // window.open 打开的是新标签页，不受 https 页面的混合内容限制。
  return `http://${host}:6080/vnc.html?autoconnect=1&resize=scale&reconnect=1`
})

/** 2A/T4：画面会话 label（默认 primary；多账号列表见下面的 sessions） */
const screenLabel = computed(() => String((props.handoff && props.handoff.label) || 'primary')
  .toLowerCase())

/* ---------------- Phase 1.2：登录会话列表（每个 label 一个登录位） ---------------- */

function makeSession(label) {
  return { label: String(label || 'primary').toLowerCase(), busy: '', cookies: 0 }
}

/** 第一个登录位的 label：优先用探测结果里的 label，否则用后端默认的 primary。 */
function seedLabel(preferred) {
  const text = String(preferred || '').trim().toLowerCase()
  if (!text) return 'primary'
  // 探测会话自带的 'user-requested' 之类不当作账号名，多人对比统一从 primary 起
  return SESSION_LABEL_ORDER.includes(text) ? text : 'primary'
}

/** 默认只有 1 个登录位；已有列表时不再重置（避免轮询/重渲染把用户删掉的会话长回来）。 */
function ensureSessions(preferred) {
  if (sessions.value.length) return sessions.value
  sessions.value = [makeSession(seedLabel(preferred))]
  return sessions.value
}

/** 下一个可用 label：primary → secondary → tertiary → quaternary。 */
function nextSessionLabel() {
  const used = new Set(sessions.value.map((item) => item.label))
  const free = SESSION_LABEL_ORDER.find((label) => !used.has(label))
  return free || ''
}

/**
 * 新增一个登录位。达到上限（4）时不再新增，返回 null，
 * 由按钮的 disabled 与「先删除不用的会话」提示兜住。
 */
function addSession(label = '') {
  if (sessions.value.length >= MAX_SESSION_LABELS) return null
  const next = String(label || nextSessionLabel() || '').trim().toLowerCase()
  if (!next || sessions.value.some((item) => item.label === next)) return null
  sessions.value = [...sessions.value, makeSession(next)]
  return next
}

/** 「加一个对比账号」：长出第二个登录位，提示条随即收起（需求已满足）。 */
function addCompareSession() {
  // 还没有任何登录位（例如探测会话还没回来）时先补上 primary，再加对比账号
  ensureSessions(props.handoff && props.handoff.label)
  const label = addSession(nextSessionLabel() || 'secondary')
  if (!label) {
    ElMessage.warning('已经到 4 个会话上限，先删除不用的会话')
    return
  }
  authzHintSnoozed.value = true
  statusMessage.value = `已新增会话 ${label}，请在这个登录位里登录另一个账号。`
}

/** 删除只影响这一个 label（后端 screen/close 按 label 释放 context）。 */
async function removeSession(target) {
  if (!target || sessions.value.length <= 1) {
    ElMessage.warning('至少要保留一个登录位')
    return
  }
  if (target.busy) return
  target.busy = 'delete'
  errorMessage.value = ''
  try {
    const res = await closeLoginHandoffScreen(props.taskId, { label: target.label })
    const data = res?.data || res || {}
    if (data.ok === false) {
      errorMessage.value = `删除会话 ${target.label} 失败：${data.reason || data.error || '未知原因'}`
      return
    }
    const rest = sessions.value.filter((item) => item.label !== target.label)
    sessions.value = rest.length ? rest : [makeSession('primary')]
    reconcileServerLabels(data, sessions.value.map((item) => item.label))
    statusMessage.value = `已删除会话 ${target.label}，其它会话不受影响。`
  } catch (e) {
    errorMessage.value = e?.message || `删除会话 ${target.label} 失败`
  } finally {
    target.busy = ''
  }
}

/** 后端在 screen / screen-close 的响应里会带 labels（真实存在的画面会话）；
 *  有就以后端为准（事实优先），没有就只用本地列表。 */
function normalizeLabel(item) {
  const raw = typeof item === 'string'
    ? item
    : (item && (item.label || item.sessionId || item.session_id)) || ''
  let text = String(raw).trim().toLowerCase()
  // helper 可能回 screen-login-<label> 形态的 sessionId，UI 只显示 label 本体
  if (text.startsWith('screen-login-')) text = text.slice('screen-login-'.length)
  return text === 'screen-login' ? '' : text
}

function reconcileServerLabels(data, fallbackLabels) {
  const serverLabels = Array.isArray(data?.labels)
    ? data.labels.map(normalizeLabel).filter(Boolean)
    : []
  const labels = serverLabels.length ? serverLabels.slice(0, MAX_SESSION_LABELS) : fallbackLabels
  if (!labels.length) return
  const known = new Map(sessions.value.map((item) => [item.label, item]))
  sessions.value = labels.map((label) => known.get(label) || makeSession(label))
}

async function openRealScreen(label = '') {
  if (!vncUrl.value) return
  const url = (props.handoff && props.handoff.url) || props.target || ''
  const target = String(label || screenLabel.value).toLowerCase()
  const row = sessions.value.find((item) => item.label === target)
  // 先在后台浏览器里真正打开这个页面（有头窗口），否则 noVNC 连上去是一片黑
  try {
    if (url) {
      screenLoading.value = true
      if (row) row.busy = 'screen'
      const res = await showLoginHandoffScreen(props.taskId, {
        url,
        label: target
      })
      const data = res?.data || res || {}
      if (data.ok === false) {
        errorMessage.value = `打开真实画面失败：${data.reason || data.error || '未知原因'}`
      } else {
        reconcileServerLabels(data, sessions.value.map((item) => item.label))
      }
    }
  } catch (e) {
    errorMessage.value = e?.message || '打开真实画面失败'
  } finally {
    screenLoading.value = false
    if (row) row.busy = ''
  }
  window.open(vncUrl.value, '_blank', 'noopener')
}

/** 人在 noVNC 里登录完成后：抓 cookie 回填（true=确认登录完成） */
async function captureScreenCookies(label = '') {
  const target = String(label || screenLabel.value).toLowerCase()
  const row = sessions.value.find((item) => item.label === target)
  cookieLoading.value = true
  if (row) row.busy = 'finish'
  try {
    // finish = 抓 cookie + 落 auth_session + 任务回 running（继续扫描）
    const res = await finishLoginHandoff(props.taskId, {
      url: (props.handoff && props.handoff.url) || props.target || '',
      resume: true,
      label: target
    })
    const data = res?.data || res || {}
    if (data.ok === false) {
      errorMessage.value = data.reason || '抓 cookie 失败'
      return
    }
    const names = (data.cookie_names || data.names || []).slice(0, 6).join(', ')
    const count = data.cookie_count || data.count || 0
    if (data.stored) {
      errorMessage.value = ''
      statusMessage.value = `已落库 auth_session（${count} 个 cookie：${names}…）。`
        + (data.resumed ? '任务已回到 running，扫描继续。' : '登录态已存，但任务未自动继续。')
      if (row) row.cookies = count
      emit('refresh')
    } else if (count > 0) {
      errorMessage.value = `抓到 ${count} 个 cookie，但落库失败：${data.store_error || '未知原因'}`
    } else {
      errorMessage.value = '画面里还没有 cookie，确认你已经在画面里点了登录'
    }
  } catch (e) {
    errorMessage.value = e?.message || '抓 cookie 失败'
  } finally {
    cookieLoading.value = false
    if (row) row.busy = ''
  }
}

/* ---------------- Phase 1.2：越权提示（authz_need_detected） ---------------- */

const authzHintEndpoint = computed(() => String(props.authzHint?.endpoint || '（后端未提供端点）'))
const authzHintReason = computed(() => String(props.authzHint?.reason || ''))

/**
 * 只在三件事同时成立时渲染提示条：
 *   1. 事件流里确实有 authz_need_detected（props.authzHint 非空）；
 *   2. 用户没点过「不再提示」（localStorage.authz_hint_dismissed）；
 *   3. 还没加过对比账号（sessions < 2）—— 有两个登录位就不需要再提示。
 */
const showAuthzHint = computed(() => Boolean(props.authzHint)
  && !authzHintDismissed.value
  && !authzHintSnoozed.value
  && sessions.value.length < 2)

/** 「暂不需要」：本次页面内收起，不写本地存储。 */
function snoozeAuthzHint() {
  authzHintSnoozed.value = true
}

/** 「不再提示」：写 localStorage，刷新后不再出现。 */
function dismissAuthzHintForever() {
  dismissAuthzHint()
  authzHintDismissed.value = true
}

const showBlocked = computed(() => blockedBiometric.value || props.state === 'blocked_biometric')
const fields = computed(() => (Array.isArray(session.value?.fields) ? session.value.fields : []))
const steps = computed(() => {
  const list = Array.isArray(session.value?.steps) ? session.value.steps : []
  if (list.length) return list
  return session.value?.step ? [session.value.step] : [{ id: 'step', title: '填写登录信息' }]
})
const stepIndex = computed(() => {
  const current = session.value?.step?.id
  const index = steps.value.findIndex((step) => step.id === current)
  return index >= 0 ? index : 0
})
const formKey = computed(() => `${adapterId.value}-${session.value?.step?.id || 'step'}-${fields.value.length}`)
const loginUrl = computed(() => {
  const meta = adapters.value.find((item) => item.id === adapterId.value)
  return session.value?.login_url || meta?.login_url || props.target || ''
})
const captcha = computed(() => session.value?.captcha || null)
const captchaImage = computed(() => {
  const image = captcha.value?.image
  if (!image) return ''
  return String(image).startsWith('data:') ? String(image) : `data:image/png;base64,${image}`
})

function seedValues(list, reset = false) {
  if (reset) {
    for (const key of Object.keys(values)) delete values[key]
  }
  for (const field of list || []) {
    if (!(field.key in values)) values[field.key] = field.type === 'checkbox' ? false : ''
  }
}

/**
 * 自由 URL 模式：把 /probe 的结果映射成面板认识的 session 形状。
 * 复用同一个渲染器，避免再造一套表单。
 */
/**
 * 自由 URL 模式的"重置本步"：重新探测同一 URL（验证码会换一张、页面状态也刷新）。
 * 之前的实现调用 loadChallenge，但没有 adapter 就什么都不做 —— 点了没反应。
 */
async function reprobe() {
  if (!props.handoff || !props.handoff.url) return
  loading.value = true
  errorMessage.value = ''
  statusMessage.value = '正在重新加载登录页（同一会话，站点才会下发验证码）…'
  try {
    // 必须走 refresh：/probe 会新开浏览器上下文，没有失败计数，验证码不会出现
    const res = await refreshLoginHandoff(props.taskId, {
      session_id: props.handoff.session_id,
      url: props.handoff.url,
      settle_ms: 1500
    })
    const info = res?.data || res || {}
    if (info && info.session_id) {
      await applyHandoff(info)
      statusMessage.value = '已重新探测'
    } else {
      errorMessage.value = '重新探测没有返回会话，请稍后再试'
    }
  } catch (e) {
    errorMessage.value = e?.message || '重新探测失败'
  } finally {
    loading.value = false
  }
}

async function applyHandoff(info, options = {}) {
  if (!info || !info.session_id) return
  const roles = info.roles || {}
  // 第 1 层：LLM 分析给出的字段（含它自己起的标签与选择器）；没有才退回规则
  const analyzed = Array.isArray(info.fields) ? info.fields : []
  const list = []
  if (analyzed.length) {
    for (const f of analyzed) {
      list.push({
        key: f.key === 'captcha' ? 'captchaCode' : f.key,
        label: f.label || (f.key === 'password' ? '密码' : f.key === 'captcha' ? '验证码' : f.key),
        label_orig: f.key === 'password' ? 'Password' : f.key === 'captcha' ? 'Captcha' : f.key,
        type: f.type === 'captcha' ? 'captcha' : (f.type || 'text'),
        // 2A/T3：<select> 的选项（安全问题这类）必须一起带过来
        options: Array.isArray(f.options) ? f.options.slice(0, 12) : [],
        required: f.required !== false,
        selector: f.selector
      })
    }
  } else {
    if (roles.username) list.push({ key: 'username', label: '账号（学工号/邮箱/手机）', label_orig: 'Username', type: 'text', required: true })
    if (roles.password) list.push({ key: 'password', label: '密码', label_orig: 'Password', type: 'password', required: true })
  }
  const cap = info.captcha || {}
  const capKind = (info.analysis && info.analysis.captcha_kind) || cap.kind || 'none'
  if (!analyzed.some((f) => f.key === 'captcha') && capKind !== 'none') {
    list.push({ key: 'captchaCode', label: '验证码', label_orig: 'Captcha', type: 'captcha', required: true })
  }
  // 只有"换了会话"才重置输入；同一会话重复渲染（事件轮询会反复触发 watch）
  // 必须保留用户已经填的账号密码，否则提交时 username 是空的（实测踩到）
  const sameSession = session.value?.__handoff?.session_id === info.session_id
  // 2A/T3：同一会话换了步骤也不能清空已填值（第二步要复用第一步的地址/账号语境）
  seedValues(list, !sameSession && !options.keepValues)
  adapterId.value = ''
  const stepNumber = Number(info.step || (session.value?.__step || 1))
  session.value = {
    login_url: info.final_url || info.url || '',
    fields: list,
    steps: [{ id: 'login', title: info.title || '登录' }],
    step: { id: 'login', title: info.title || '登录' },
    captcha: capKind && capKind !== 'none'
      ? { id: info.session_id, image: cap.image || '', refreshable: true }
      : null,
    __step: stepNumber,
    // 只有分析器给出的字段才渲染表单（见模板注释）
    __analyzed: analyzed.length > 0,
    __handoff: info
  }
  if (capKind && capKind !== 'none' && !cap.image) {
    // 第二步的验证码是 api-json 形态，靠 grab 现取；reload 会把刚进入的页面刷回第一步，
    // 所以第 2 步之后一律 reload=false。
    await refreshCaptcha(stepNumber <= 1)
  }
}

function clearPasswordValues() {
  for (const field of fields.value) {
    if (field.type === 'password') values[field.key] = ''
  }
}

function stopCooldown() {
  if (cooldownTimer) {
    clearInterval(cooldownTimer)
    cooldownTimer = null
  }
}

function startCooldown(seconds) {
  stopCooldown()
  cooldown.value = Math.max(0, Number(seconds) || 0)
  if (cooldown.value <= 0) return
  cooldownTimer = window.setInterval(() => {
    cooldown.value -= 1
    if (cooldown.value <= 0) stopCooldown()
  }, 1000)
}

/**
 * 登录模式 + 没有 handoff 数据 → 直接用任务目标 URL 探测真实页面。
 * 为什么需要（用户实测）：/login-handoff 失败时，面板会回落到 adapter 列表，
 * 显示"AIAS 本地登录 / /login"，看起来像"又变成本地了"。
 * 这里改成：先按真实 URL 自动探测，失败才提示错误，绝不静默换成 adapter。
 */
async function autoProbe() {
  const url = String(props.target || '').trim()
  if (!/^https?:\/\//i.test(url)) {
    errorMessage.value = '任务目标不是 http(s) 地址，无法自动探测登录页'
    return false
  }
  loading.value = true
  errorMessage.value = ''
  statusMessage.value = '正在探测真实登录页…'
  try {
    const res = await startLoginHandoff(props.taskId, { url, settle_ms: 2500 })
    const info = res?.data || res || {}
    if (info && info.session_id) {
      await applyHandoff(info)
      statusMessage.value = ''
      return true
    }
    errorMessage.value = '探测没有返回会话，请点「重新探测」重试'
    return false
  } catch (e) {
    errorMessage.value = e?.message || '探测登录页失败'
    return false
  } finally {
    loading.value = false
  }
}

async function loadAdapters() {
  // 自由 URL 模式（login-handoff）：不加载 adapter，也不走 challenge，
  // 否则 onMounted 的 loadAdapters 会在 applyHandoff 之后覆盖 session。
  if (props.handoff && props.handoff.session_id) {
    await applyHandoff(props.handoff)
    return
  }
  // 登录任务但还没探测结果（例如上次 /login-handoff 失败）：自己探测一次，
  // 不要回落到 adapter —— 那会显示成"AIAS 本地登录"，让人以为又变成本地了。
  if (props.mode === 'login' && await autoProbe()) {
    return
  }
  loading.value = true
  errorMessage.value = ''
  try {
    const res = await getTaskAuthAdapters(props.taskId)
    const data = res?.data
    adapters.value = Array.isArray(data) ? data : Array.isArray(data?.items) ? data.items : []
    if (!adapterId.value && adapters.value.length) {
      const preferred = adapters.value.find((item) => item.id === props.preferredAdapter)
      adapterId.value = preferred?.id || adapters.value[0].id
      await loadChallenge()
    } else if (adapterId.value && props.preferredAdapter
      && adapterId.value !== props.preferredAdapter
      && adapters.value.some((item) => item.id === props.preferredAdapter)) {
      // 任务事件里记录的 Adapter 与当前选择不一致时，回到任务实际在用的那个
      adapterId.value = props.preferredAdapter
      await loadChallenge()
    }
  } catch (e) {
    errorMessage.value = e?.message || 'Adapter 加载失败'
  } finally {
    loading.value = false
  }
}

async function loadChallenge() {
  if (!adapterId.value) return
  loading.value = true
  errorMessage.value = ''
  statusMessage.value = ''
  needsBrowser.value = false
  browserSession.value = null
  stopCooldown()
  cooldown.value = 0
  try {
    const res = await createTaskAuthChallenge(props.taskId, adapterId.value)
    // 自由 URL 模式优先：loadAdapters 的异步 challenge 可能在 applyHandoff 之后返回，
    // 若此处照常赋值会把探测出来的表单覆盖成 adapter 的表单（实测踩到）。
    if (props.handoff && props.handoff.session_id) {
      loading.value = false
      return
    }
    session.value = res?.data || null
    seedValues(fields.value, true)
    if (!session.value) errorMessage.value = 'Adapter 没有返回登录步骤'
  } catch (e) {
    session.value = null
    errorMessage.value = e?.message || '登录步骤加载失败'
  } finally {
    loading.value = false
  }
}

async function refreshCaptcha(reload = true) {
  // 自由 URL 模式：走 /login-handoff/captcha（helper grab）。
  // 原来这里调 adapter 的 refreshTaskAuthCaptcha，没有 adapter_id 就报"adapter_id 必填"，
  // 验证码图永远加载不出来 —— 用户截图里的满屏 toast 就是这个。
  if (props.handoff && props.handoff.session_id) {
    captchaLoading.value = true
    errorMessage.value = ''
    try {
      const res = await grabLoginHandoffCaptcha(props.taskId, {
        session_id: props.handoff.session_id,
        selector: '',
        reload: Boolean(reload),
        url: props.handoff.url || ''
      })
      const data = res?.data || res || {}
      if (data.ok && data.image) {
        if (session.value) {
          session.value = {
            ...session.value,
            captcha: { ...(session.value.captcha || {}), id: props.handoff.session_id, image: data.image }
          }
        }
        statusMessage.value = `验证码已更新（${data.source || 'grab'}，${data.bytes || 0} 字节）`
      } else {
        errorMessage.value = data.reason || data.error || '没取到验证码图'
        if (data.error === 'captcha_not_found') {
          errorMessage.value = '当前页面上没有验证码元素；如果站点要求验证码，请点"打开真实画面"看一眼'
        }
      }
    } catch (e) {
      errorMessage.value = e?.message || '取图失败'
    } finally {
      captchaLoading.value = false
    }
    return
  }
  await refreshCaptchaAdapter()
}

async function refreshCaptchaAdapter() {
  if (!session.value || captchaLoading.value) return
  captchaLoading.value = true
  errorMessage.value = ''
  try {
    const res = await refreshTaskAuthCaptcha(props.taskId, {
      adapter_id: adapterId.value,
      session_token: session.value.session_token
    })
    const data = res?.data || {}
    const next = data.captcha || data
    if (next && (next.id || next.image)) {
      session.value = { ...session.value, captcha: next }
    }
  } catch (e) {
    errorMessage.value = e?.message || '验证码刷新失败'
  } finally {
    captchaLoading.value = false
  }
}

async function sendCode() {
  if (!session.value || cooldown.value > 0 || sendingCode.value) return
  sendingCode.value = true
  errorMessage.value = ''
  try {
    const res = await sendTaskAuthCode(props.taskId, {
      adapter_id: adapterId.value,
      session_token: session.value.session_token,
      values: { ...values }
    })
    const seconds = Number(
      res?.data?.cooldown_seconds ?? session.value?.send_code?.cooldown_seconds ?? 60
    )
    startCooldown(seconds || 60)
    statusMessage.value = res?.data?.message || '验证码已发送，请在目标站点查看'
  } catch (e) {
    errorMessage.value = e?.message || '发送验证码失败'
  } finally {
    sendingCode.value = false
  }
}

async function submit() {
  // 自由 URL 模式：交给 login-handoff/answer（账号+验证码+提交一次完成）
  const handoff = session.value?.__handoff
  if (handoff && handoff.session_id) {
    submitting.value = true
    errorMessage.value = ''
    try {
      // 2A/T3：字段不再写死 username/password —— 第二步是 email_code / captchaCode /
      // question / invite 这类任意 key，必须把自己这一屏的字段连选择器一起发过去。
      const payloadFields = {}
      for (const field of fields.value) {
        if (field.type === 'captcha') continue
        const value = values[field.key] ?? ''
        if (field.type === 'select' && !value) continue  // 选择框留空就让站点用它自己的默认值
        payloadFields[field.key] = field.selector
          ? { value, selector: field.selector }
          : value
      }
      const captchaField = fields.value.find((field) => field.type === 'captcha')
      const res = await answerLoginHandoff(props.taskId, {
        session_id: handoff.session_id,
        value: values.captchaCode || '',
        // 显式给图形码输入框的选择器：多步站点的 email_code 里也含 "code"，
        // 让 helper 自己猜会把验证码填进邮箱码框（实测）。
        selector: captchaField?.selector || '',
        fields: payloadFields,
        submit: true
      })
      const data = res?.data || res || {}
      const siteText = (data.site_message && data.site_message.text) || ''
      const filledCount = Object.keys((data.fill && data.fill.filled) || {}).length
      const fillErrors = (data.fill && data.fill.errors) || []
      if (data.ok === false) {
        errorMessage.value = data.error || data.reason || '提交失败'
      } else if (data.outcome === 'login_succeeded') {
        // 站点已经说"登录成功"（URL 可能还挂在 /login）：自动落库登录态 + 回 running，
        // 不再要求人再点一次"我已完成"（2A/T3 ④）。
        statusMessage.value = '站点已确认登录成功，正在落库登录态…'
        try {
          const fin = await finishLoginHandoff(props.taskId, {
            url: handoff.url,
            resume: true,
            label: screenLabel.value,
            session_id: handoff.session_id
          })
          const finData = fin?.data || fin || {}
          if (finData.stored) {
            statusMessage.value = `登录态已落库（${finData.cookie_count || 0} 个 cookie）`
              + (finData.resumed ? '，任务已回到 running' : '，任务状态未切换')
            emit('refresh')
          } else {
            errorMessage.value = finData.reason || '登录成功但没有可用 cookie'
          }
        } catch (e) {
          errorMessage.value = e?.message || '登录态落库失败'
        }
      } else if (data.outcome === 'still_login') {
        // 服务端已在同一会话里刷新过一次：能拿到新字段就是"自动进入下一步"，
        // 拿不到（step_advanced=false）就保持原样，不再无意义刷新。
        if (data.step_advanced && Array.isArray(data.fields) && data.fields.length) {
          await applyHandoff({ ...data, session_id: handoff.session_id, url: handoff.url },
            { keepValues: true })
          statusMessage.value = `已进入第 ${data.step} 步，字段已自动更新`
        } else {
          statusMessage.value = ''
        }
        errorMessage.value = siteText
          ? `站点返回：${siteText}`
          : '站点未通过但没给错误文案（常见：验证码与图不配对、密码错，'
            + '或 CSRF token 已过期）。建议直接用「打开真实画面」登录。'
        if (fillErrors.length) {
          errorMessage.value += `（未填上的字段：${fillErrors.join(', ')}）`
        }
      } else if (data.outcome === 'left_login') {
        errorMessage.value = ''
        statusMessage.value = `已离开登录页（cookie ${data.cookie_count || 0} 个），继续扫描`
        clearPasswordValues()
      } else {
        errorMessage.value = ''
        statusMessage.value = data.submitted
          ? `已提交：填了 ${filledCount} 个字段，当前 URL ${data.url || ''}`
          : '已填好，等待提交'
        if (siteText) statusMessage.value += `｜站点：${siteText}`
      }
    } catch (e) {
      errorMessage.value = e?.message || '提交失败'
    } finally {
      submitting.value = false
    }
    return
  }
  if (!session.value || submitting.value) return
  submitting.value = true
  errorMessage.value = ''
  statusMessage.value = ''
  try {
    const res = await submitTaskAuth(props.taskId, {
      adapter_id: adapterId.value,
      session_token: session.value.session_token,
      step: session.value.step?.id,
      values: { ...values }
    })
    const data = res?.data || {}
    if (data.blocked_biometric) {
      blockedBiometric.value = true
      needsBrowser.value = false
      errorMessage.value = data.message || '目标站点要求刷脸验证，请改用浏览器接管。'
      return
    }
    if (data.needs_browser) {
      needsBrowser.value = true
    }
    if (!data.ok) {
      errorMessage.value = data.message || '提交失败，请检查字段后重试'
      return
    }
    if (data.next_step) {
      session.value = {
        ...session.value,
        step: data.next_step,
        fields: Array.isArray(data.fields) && data.fields.length ? data.fields : session.value.fields,
        // 下一步可能自带新的图形验证码（AI 在 next_step 时下发），必须一起更新，
        // 否则第二步会显示“验证码图片未加载”。
        captcha: data.captcha || session.value.captcha
      }
      seedValues(fields.value)
    } else {
      statusMessage.value = data.message || '登录完成，任务继续执行'
      emit('refresh')
    }
  } catch (e) {
    errorMessage.value = e?.message || '提交失败，请重试'
  } finally {
    submitting.value = false
    clearPasswordValues()
  }
}

async function openBrowser() {
  browserLoading.value = true
  errorMessage.value = ''
  try {
    const res = await openTaskBrowser(props.taskId, loginUrl.value || 'about:blank')
    browserSession.value = res?.data || null
    if (!browserSession.value) {
      errorMessage.value = '浏览器接管没有返回会话'
    } else {
      ElMessage.success(browserSession.value.mode === 'novnc' ? '已创建 noVNC 会话' : '已在宿主机打开浏览器窗口')
    }
  } catch (e) {
    errorMessage.value = e?.message || '浏览器接管失败'
  } finally {
    browserLoading.value = false
  }
}

async function copyLoginUrl() {
  try {
    await navigator.clipboard.writeText(loginUrl.value)
    ElMessage.success('登录页地址已复制')
  } catch {
    ElMessage.warning('复制失败，请手动选择地址')
  }
}

function openLoginUrl() {
  if (loginUrl.value) window.open(loginUrl.value, '_blank', 'noopener,noreferrer')
}

/* ---------------- N-36 后半：跨任务枚举 label（选上次用过的那个） ---------------- */

/** 别的任务里用过的 label（后端 GET /login-handoff/screens，不含任何 cookie 明文）。 */
const remoteLabels = ref([])
const remoteLoading = ref(false)

async function loadRemoteLabels() {
  remoteLoading.value = true
  try {
    const res = await fetchLoginHandoffScreens({ limit: 50 })
    const body = res && res.data !== undefined ? res.data : res
    const rows = Array.isArray(body) ? body : (body && body.records) || []
    const used = new Set(sessions.value.map((item) => item.label))
    const seen = new Set()
    remoteLabels.value = rows
      .filter((row) => row && row.label && row.usable !== false)
      .filter((row) => {
        const label = String(row.label).toLowerCase()
        if (used.has(label) || seen.has(label)) return false
        seen.add(label)
        return true
      })
      .map((row) => ({ label: String(row.label).toLowerCase(), task_id: row.task_id || '' }))
  } catch (e) {
    // 跨任务枚举是"锦上添花"：接口不可用时面板照旧工作，不弹错误、不占布局
    remoteLabels.value = []
  } finally {
    remoteLoading.value = false
  }
}

/** 采用别的任务里的 label：等价于"新建一个登录位"，只是名字沿用上次的。 */
function adoptRemoteLabel(label) {
  const text = String(label || '').trim().toLowerCase()
  if (!text) return
  const added = addSession(text)
  if (!added) {
    ElMessage.warning('这个 label 已经在列表里，或已经到 4 个会话上限')
    return
  }
  statusMessage.value = `已复用 ${text} 这个登录位（来自其它任务的会话记录），在这里重新登录即可。`
}

onMounted(() => {
  loadAdapters()
  loadRemoteLabels()
})
onBeforeUnmount(stopCooldown)

// 事件是异步加载的：面板先挂载、随后才知道任务实际在用的 Adapter。
watch(() => props.preferredAdapter, (next) => {
  if (props.handoff && props.handoff.session_id) return
  if (!next || next === adapterId.value) return
  if (!adapters.value.some((item) => item.id === next)) return
  adapterId.value = next
  loadChallenge()
})
</script>

<style scoped>
.auth-screen__text { flex: 1 1 320px; min-width: 240px; }
.auth-screen__title {
  margin: 0 0 4px;
  font-size: 15px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--el-text-color-primary);
}
.auth-screen__desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.5;
  color: var(--el-text-color-secondary);
}
.auth-screen__actions {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-shrink: 0;
}
.auth-screen__primary {
  border: none;
  border-radius: 980px;
  padding: 0 18px;
  height: 34px;
  font-weight: 500;
  color: #fff;
  background: #0071e3;
}
.auth-screen__primary:hover { background: #0077ed; }
.auth-screen__secondary {
  border-radius: 980px;
  padding: 0 16px;
  height: 34px;
  font-weight: 500;
  border: 1px solid var(--el-border-color);
  background: transparent;
}
.auth-note {
  margin: 12px 0 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--el-text-color-secondary);
}

.auth-panel {
  padding: 20px;
  margin-bottom: 16px;
  border-color: rgba(178, 80, 0, 0.22);
}

.auth-panel.is-blocked {
  border-color: rgba(215, 0, 21, 0.24);
}

.auth-panel__head {
  display: flex;
  align-items: flex-start;
  gap: 16px;
  justify-content: space-between;
  flex-wrap: wrap;
}

.auth-panel__title {
  min-width: 0;
}

.auth-panel__actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.adapter-select {
  width: 220px;
}

.auth-url {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 14px;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  flex-wrap: wrap;
}

.auth-url__label {
  flex: none;
  color: var(--text-3);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
}

.auth-url__value {
  min-width: 0;
  overflow: hidden;
  color: var(--blue);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.auth-url__actions {
  display: flex;
  gap: 6px;
  margin-left: auto;
}

.auth-banner {
  display: flex;
  align-items: center;
  gap: 16px;
  justify-content: space-between;
  margin-top: 14px;
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  flex-wrap: wrap;
}

.auth-banner--blocked {
  border-color: rgba(215, 0, 21, 0.22);
  background: rgba(215, 0, 21, 0.045);
}

/* Phase 1.2 越权提示条：注意是"条"，不是弹窗；窄屏时按钮换行而不是把文字挤成竖列。 */
.auth-banner--authz {
  border-color: rgba(0, 113, 227, 0.24);
  background: rgba(0, 113, 227, 0.04);
}

.auth-banner__main {
  flex: 1 1 320px;
  min-width: 240px;
}

.auth-banner__reason {
  margin-top: 4px;
  color: var(--text-3);
  font-family: var(--mono);
  font-size: 11px;
  word-break: break-all;
}

.auth-banner__actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  flex: 0 0 auto;
}

/* Phase 1.2 会话列表：一行一个 label，按钮不换行挤在一起。 */
.auth-sessions {
  margin-top: 12px;
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}

.auth-sessions__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}

.auth-sessions__title {
  margin: 0;
  color: var(--text);
  font-size: 13px;
  font-weight: 600;
}

.auth-sessions__list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 10px 0 0;
  padding: 0;
  list-style: none;
}

.auth-session {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface);
  flex-wrap: wrap;
}

.auth-session__name {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.auth-session__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--text-3);
  flex: none;
}

.auth-session__dot.is-ready {
  background: var(--green);
}

.auth-session__cookies {
  color: var(--green);
}

.auth-session__actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.auth-sessions__foot {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 10px;
  flex-wrap: wrap;
}

.auth-sessions__limit {
  color: var(--orange);
}

.auth-banner strong {
  display: block;
  font-size: 13px;
  font-weight: 600;
}

.auth-banner p {
  max-width: 620px;
  margin: 4px 0 0;
  color: var(--text-2);
  font-size: 12.5px;
}

.auth-browser {
  margin-top: 12px;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}

.auth-browser__frame {
  width: 100%;
  height: 420px;
  margin-top: 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface);
}

.auth-progress {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 18px 0 14px;
}

.auth-progress__label {
  color: var(--text);
  font-family: var(--mono);
  font-size: 11px;
  letter-spacing: 0.04em;
}

.auth-progress__dots {
  display: flex;
  gap: 4px;
}

.auth-progress__dot {
  width: 18px;
  height: 4px;
  border-radius: 2px;
  background: var(--fill);
  transition: background-color 220ms ease;
}

.auth-progress__dot.is-current {
  background: var(--blue);
}

.auth-progress__dot.is-done {
  background: color-mix(in srgb, var(--blue) 45%, var(--fill));
}

.auth-form {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px 16px;
  animation: auth-step-in 220ms cubic-bezier(0.32, 0.72, 0, 1);
}

@keyframes auth-step-in {
  from {
    opacity: 0;
    transform: translateY(6px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

.auth-field {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 5px;
}

.auth-field__label {
  display: flex;
  align-items: baseline;
  gap: 6px;
  flex-wrap: wrap;
  color: var(--text-2);
  font-size: 12px;
  font-weight: 550;
}

.auth-field__orig {
  color: var(--text-3);
  font-family: var(--mono);
  font-size: 10px;
  font-weight: 400;
}

.auth-field__req {
  padding: 0 5px;
  border-radius: 4px;
  background: var(--fill);
  color: var(--text-3);
  font-size: 9.5px;
}

.auth-field__hint {
  margin: 0;
  color: var(--text-3);
  font-size: 11px;
}

.auth-checkbox {
  min-height: 32px;
}

[data-test='field-captcha'],
[data-test='field-code'] {
  grid-column: span 1;
}

.auth-captcha {
  display: grid;
  grid-template-columns: auto auto minmax(0, 1fr);
  align-items: center;
  gap: 8px;
}

.auth-captcha__image {
  width: 104px;
  height: 36px;
  border: 1px solid var(--line);
  border-radius: 6px;
  object-fit: cover;
  background: var(--surface);
}

.auth-captcha__placeholder {
  padding: 0 10px;
  color: var(--text-3);
  font-size: 11.5px;
}

.auth-captcha__input {
  min-width: 0;
}

.auth-sms {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 8px;
}

.auth-error {
  grid-column: 1 / -1;
  margin: 0;
  padding: 9px 12px;
  border: 1px solid rgba(215, 0, 21, 0.2);
  border-radius: var(--radius-sm);
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12.5px;
}

.auth-status {
  grid-column: 1 / -1;
  margin: 0;
  color: var(--green);
  font-size: 12.5px;
}

.auth-form__actions {
  grid-column: 1 / -1;
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 2px;
}

.auth-skeleton {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 18px;
}

.skeleton-line {
  height: 36px;
  border-radius: var(--radius-sm);
  background: var(--fill);
  animation: pulse 1.4s ease-in-out infinite;
}

@keyframes pulse {
  50% { opacity: 0.55; }
}

@media (max-width: 900px) {
  .auth-form {
    grid-template-columns: 1fr;
  }
  .auth-captcha {
    grid-template-columns: auto minmax(0, 1fr);
  }
  .auth-captcha__image,
  .auth-captcha__placeholder {
    grid-column: 1;
  }
  .auth-captcha__image {
    width: 104px;
  }
  .auth-captcha__input {
    grid-column: 1 / -1;
  }
  .auth-panel__actions {
    width: 100%;
  }
  .adapter-select {
    flex: 1;
    width: auto;
  }
}
</style>
