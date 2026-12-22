<template>
  <div class="auth-screen" data-test="login-page">
    <!-- 左屏：Apple 式留白 + 单色龙首符号 + 巨型 AIAS 字标 -->
    <section
      ref="stageRef"
      class="login-stage"
      aria-label="AIAS 品牌展示"
      @pointermove="onStagePointerMove"
      @pointerleave="onStagePointerLeave"
    >
      <header class="stage-top">
        <span class="stage-top__brand">
          <i class="stage-top__dot" aria-hidden="true"></i>AIAS <em>Security Operations</em>
        </span>
        <span class="stage-top__meta">Access Terminal 01</span>
      </header>

      <div class="stage-core">
        <div class="stage-emblem">
          <div class="emblem-orbit" aria-hidden="true">
            <svg viewBox="0 0 320 320" focusable="false">
              <circle class="emblem-orbit__track" cx="160" cy="160" r="154" />
              <circle class="emblem-orbit__arc" cx="160" cy="160" r="154" pathLength="100" />
              <circle class="emblem-orbit__dot" cx="160" cy="6" r="2.5" />
            </svg>
          </div>
          <div class="stage-emblem__float">
            <AiasDragonMark class="stage-emblem__mark" />
          </div>
        </div>

        <div class="stage-wordmark" role="img" aria-label="AIAS">
          <span class="wordmark__text" aria-hidden="true">AIAS</span>
        </div>
        <div class="wordmark-progress" aria-hidden="true">
          <span class="wordmark-progress__bar"></span>
        </div>
      </div>

      <footer class="stage-foot">
        <span class="stage-foot__label">安全运营工作台</span>
        <span class="stage-foot__rule" aria-hidden="true"></span>
        <span class="stage-foot__label stage-foot__label--en">AIAS Dragon Mark</span>
      </footer>
    </section>

    <!-- 右屏：身份校验，真实登录逻辑不变 -->
    <section class="auth-panel" data-test="identity-panel" aria-label="身份校验">
      <div class="identity">
        <div class="identity__top">
          <div class="identity__brand">
            <span class="identity__brand-mark" aria-hidden="true">A</span>
            <span class="identity__brand-name">AIAS <em>安全运营工作台</em></span>
          </div>
          <span class="status-chip" data-test="login-channel">
            <i class="status-chip__led" aria-hidden="true"></i>SECURE CHANNEL
          </span>
        </div>

        <header class="identity__head">
          <h1 class="identity__title">身份校验</h1>
          <p class="identity__subtitle">IDENTITY VERIFICATION</p>
          <p class="identity__desc">使用你的账户继续。</p>
        </header>

        <!-- 纯装饰仪表条：本地时钟 + 心跳波形，不代表任何业务指标 -->
        <div class="identity__rail">
          <span class="identity__clock-wrap">
            <span class="identity__rail-label">LOCAL TIME</span>
            <span class="identity__clock" data-test="login-clock">{{ clockText }}</span>
          </span>
          <span class="heartbeat" aria-hidden="true">
            <span class="identity__rail-label">HEARTBEAT</span>
            <svg class="heartbeat__wave" viewBox="0 0 96 24" preserveAspectRatio="none" focusable="false">
              <path class="heartbeat__track" d="M 0 12 H 24 L 31 12 L 37 4 L 45 20 L 51 8 L 57 12 H 96" />
              <path class="heartbeat__pulse" d="M 0 12 H 24 L 31 12 L 37 4 L 45 20 L 51 8 L 57 12 H 96" />
            </svg>
          </span>
        </div>

        <el-form
          ref="formRef"
          class="identity__form"
          :model="form"
          :rules="rules"
          label-position="top"
          data-test="login-form"
          @submit.prevent="handleLogin"
        >
          <el-form-item prop="username">
            <template #label>
              <span class="field-label">用户名<span class="field-label__en">OPERATOR</span></span>
            </template>
            <el-input v-model="form.username" data-test="login-username" placeholder="用户名" autocomplete="username" />
          </el-form-item>

          <el-form-item prop="password">
            <template #label>
              <span class="field-label">密码<span class="field-label__en">PASSCODE</span></span>
            </template>
            <el-input
              v-model="form.password"
              data-test="login-password"
              type="password"
              placeholder="密码"
              show-password
              autocomplete="current-password"
              @keyup.enter="handleLogin"
            />
          </el-form-item>

          <el-form-item prop="captchaCode">
            <template #label>
              <span class="field-label">验证码<span class="field-label__en">CAPTCHA</span></span>
            </template>
            <div class="auth-captcha">
              <el-input
                v-model="form.captchaCode"
                data-test="login-captcha"
                placeholder="验证码"
                autocomplete="off"
                @keyup.enter="handleLogin"
              />
              <button
                type="button"
                class="auth-captcha__btn"
                title="点击刷新验证码"
                aria-label="刷新验证码"
                @click="fetchCaptcha"
              >
                <img v-if="captchaImage" :src="captchaImage" alt="验证码" data-test="login-captcha-image" />
                <span v-else class="auth-captcha__empty">点击获取</span>
              </button>
            </div>
          </el-form-item>

          <div class="identity__options">
            <el-checkbox v-model="form.remember" data-test="login-remember">记住我（7 天）</el-checkbox>
          </div>

          <p v-if="authError" class="identity__alert" role="alert" data-test="login-error">{{ authError }}</p>

          <div class="auth-actions">
            <el-button type="primary" class="auth-submit" data-test="login-submit" :loading="loading" @click="handleLogin">
              <span class="auth-submit__label">
                {{ loading ? '校验中…' : '登录' }}
                <span v-if="!loading" class="auth-submit__arrow" aria-hidden="true">→</span>
              </span>
            </el-button>
          </div>
        </el-form>

        <footer class="identity__foot">
          <router-link class="identity__back" to="/welcome">
            <span aria-hidden="true">←</span> 返回首页
          </router-link>
          <span class="identity__version" data-test="login-version">AIAS · v{{ appVersion }}</span>
        </footer>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import pkg from '../../package.json'
import AiasDragonMark from '@/components/AiasDragonMark.vue'
import request from '@/utils/request'
import { useUserStore } from '@/store/user'
import { saveSession } from '@/utils/auth'
import router from '@/router'

const formRef = ref(null)
const loading = ref(false)
const captchaImage = ref('')
const authError = ref('')
const appVersion = pkg?.version || '未知'
const stageRef = ref(null)

const form = reactive({
  username: '',
  password: '',
  captchaId: '',
  captchaCode: '',
  remember: localStorage.getItem('sx_remember') !== '0'
})

const rules = {
  username: [{ required: true, message: '请输入用户名', trigger: 'blur' }],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }],
  captchaCode: [{ required: true, message: '请输入验证码', trigger: 'blur' }]
}

const userStore = useUserStore()

/* ---------- 本地时钟（界面装饰，只读本机时间） ---------- */
const now = ref(new Date())
let clockTimer = null

function pad2(value) {
  return String(value).padStart(2, '0')
}

const clockText = computed(
  () => `${pad2(now.value.getHours())}:${pad2(now.value.getMinutes())}:${pad2(now.value.getSeconds())}`
)

/* ---------- 指针轻微视差：仅精细指针 + 未开启减少动效时启用 ---------- */
let parallaxFrame = 0
let parallaxPoint = null

function matchMediaSafe(query) {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return null
  try {
    return window.matchMedia(query)
  } catch {
    return null
  }
}

function canParallax() {
  const reduce = matchMediaSafe('(prefers-reduced-motion: reduce)')
  if (reduce?.matches) return false
  const fine = matchMediaSafe('(pointer: fine)')
  return fine ? fine.matches : false
}

function commitParallax() {
  parallaxFrame = 0
  const el = stageRef.value
  if (!el || !parallaxPoint) return
  el.style.setProperty('--px', parallaxPoint.x.toFixed(3))
  el.style.setProperty('--py', parallaxPoint.y.toFixed(3))
}

function scheduleParallax() {
  if (parallaxFrame || typeof requestAnimationFrame !== 'function') return
  parallaxFrame = requestAnimationFrame(commitParallax)
}

function onStagePointerMove(event) {
  if (!canParallax()) return
  const el = stageRef.value
  if (!el) return
  const rect = el.getBoundingClientRect()
  if (!rect.width || !rect.height) return
  const x = ((event.clientX - rect.left) / rect.width - 0.5) * 2
  const y = ((event.clientY - rect.top) / rect.height - 0.5) * 2
  parallaxPoint = {
    x: Math.max(-1, Math.min(1, x)),
    y: Math.max(-1, Math.min(1, y))
  }
  scheduleParallax()
}

function onStagePointerLeave() {
  parallaxPoint = { x: 0, y: 0 }
  scheduleParallax()
}

onMounted(() => {
  fetchCaptcha()
  clockTimer = setInterval(() => {
    now.value = new Date()
  }, 1000)
})

onBeforeUnmount(() => {
  if (clockTimer) clearInterval(clockTimer)
  clockTimer = null
  if (parallaxFrame && typeof cancelAnimationFrame === 'function') {
    cancelAnimationFrame(parallaxFrame)
  }
  parallaxFrame = 0
  parallaxPoint = null
})

async function fetchCaptcha() {
  try {
    const res = await request.get('/captcha')
    if (res.captchaId && res.image) {
      form.captchaId = res.captchaId
      captchaImage.value = `data:image/png;base64,${res.image}`
    }
  } catch {
    // The login form remains usable; the error is shown by the request layer.
  }
}

async function handleLogin() {
  if (loading.value) return
  authError.value = ''
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return
  loading.value = true
  try {
    const res = await request.post('/auth/login', form)
    if (res.code === 200) {
      const data = res.data
      if (!data || !data.accessToken) throw new Error('登录响应异常，请重试')
      saveSession({
        accessToken: data.accessToken,
        refreshToken: data.refreshToken,
        username: data.username
      }, form.remember)

      try {
        const permRes = await request.get('/user/permissions')
        userStore.setUser({ username: data.username, permissions: permRes.data || [] })
      } catch {
        userStore.setUser({ username: data.username, permissions: [] })
      }

      if (data.mustChangePassword) {
        sessionStorage.setItem('must_change_password', '1')
        ElMessage.warning('请先修改密码')
        router.push('/settings/account')
      } else {
        sessionStorage.setItem('must_change_password', '0')
        ElMessage.success('登录成功')
        router.push('/')
      }
    } else {
      authError.value = res.message || '登录失败'
      ElMessage.error(authError.value)
      fetchCaptcha()
    }
  } catch (e) {
    authError.value = e?.message || '登录失败，请重试'
    fetchCaptcha()
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
/* ============================================================
   Apple-inspired light-first 登录大屏
   颜色、字体、圆角、阴影全部取自 apple.css 的全局 tokens；
   html[data-theme="dark"] 时自动切换为深色 tokens。
   ============================================================ */
.auth-screen {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
  width: 100%;
  height: 100vh;
  height: 100dvh;
  min-height: 640px;
  overflow: hidden;
  background: var(--bg);
  color: var(--text);
  font-family: var(--font);
  font-size: 14px;
  line-height: 1.45;
  text-align: left;
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
}

.auth-screen ::selection {
  background: var(--blue-soft);
  color: var(--text);
}

/* ============================================================
   左屏 · 产品页式展示舞台
   ============================================================ */
.login-stage {
  position: relative;
  isolation: isolate;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  padding: clamp(22px, 3.4vh, 38px) clamp(24px, 4vw, 64px) clamp(18px, 2.8vh, 30px);
  overflow: hidden;
  background:
    radial-gradient(
      ellipse 62% 54% at 50% 40%,
      color-mix(in srgb, var(--surface) 86%, transparent) 0%,
      transparent 72%
    ),
    linear-gradient(
      180deg,
      var(--bg) 0%,
      color-mix(in srgb, var(--bg) 86%, var(--surface)) 58%,
      color-mix(in srgb, var(--bg) 94%, var(--text)) 100%
    );
}

.stage-top,
.stage-foot {
  position: relative;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  font-family: var(--mono);
  font-size: 10.5px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  white-space: nowrap;
}

.stage-top {
  color: var(--text-3);
}

.stage-top__brand {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  color: var(--text-2);
  font-weight: 600;
}

.stage-top__brand em {
  font-style: normal;
  font-weight: 400;
  color: var(--text-3);
  letter-spacing: 0.18em;
}

.stage-top__dot {
  flex: none;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--blue);
  box-shadow: 0 0 0 3px var(--blue-soft);
}

.stage-top__meta {
  color: var(--text-3);
}

.stage-core {
  position: relative;
  z-index: 2;
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: clamp(4px, 1.4vh, 16px);
  width: 100%;
  min-height: 0;
}

/* 龙首符号 + 缓慢旋转的细线轨道；位移交给指针视差与内层浮动 */
.stage-emblem {
  position: relative;
  flex: none;
  display: grid;
  place-items: center;
  width: clamp(190px, min(39vh, 29vw), 430px);
  aspect-ratio: 1;
  transform: translate3d(calc(var(--px, 0) * 10px), calc(var(--py, 0) * 8px), 0);
  transition: transform 0.9s cubic-bezier(0.2, 0.8, 0.2, 1);
}

.emblem-orbit {
  position: absolute;
  inset: -9%;
  z-index: 0;
  pointer-events: none;
}

.emblem-orbit svg {
  display: block;
  width: 100%;
  height: 100%;
  overflow: visible;
  transform-origin: 50% 50%;
  animation: auth-orbit 46s linear infinite;
}

.emblem-orbit__track {
  fill: none;
  stroke: var(--line-strong);
  stroke-width: 1;
  opacity: 0.7;
}

.emblem-orbit__arc {
  fill: none;
  stroke: var(--blue);
  stroke-width: 1.5;
  stroke-linecap: round;
  stroke-dasharray: 22 78;
  opacity: 0.72;
}

.emblem-orbit__dot {
  fill: var(--blue);
  opacity: 0.5;
}

.stage-emblem__float {
  position: relative;
  z-index: 1;
  display: grid;
  place-items: center;
  width: 84%;
  height: 84%;
  animation: auth-float 9s ease-in-out infinite;
}

.stage-emblem__mark {
  width: 100%;
  height: 100%;
}

/* 巨型 AIAS 字标：系统字体、极紧字距、克制的石墨/银灰层次 */
.stage-wordmark {
  position: relative;
  z-index: 2;
  display: flex;
  justify-content: center;
  max-width: 100%;
  color: var(--text);
  font-family: var(--font);
  font-size: clamp(6rem, 20vw, 25rem);
  font-weight: 800;
  line-height: 0.82;
  letter-spacing: -0.065em;
  user-select: none;
  pointer-events: none;
  transform: translate3d(calc(var(--px, 0) * -5px), calc(var(--py, 0) * -3px), 0);
  transition: transform 1s cubic-bezier(0.2, 0.8, 0.2, 1);
}

.wordmark__text {
  display: block;
  padding: 0 0.045em 0.035em 0.02em;
  color: var(--text);
  background: linear-gradient(
    180deg,
    var(--text) 0%,
    color-mix(in srgb, var(--text) 86%, var(--surface)) 46%,
    color-mix(in srgb, var(--text) 56%, var(--surface)) 100%
  );
  -webkit-background-clip: text;
  background-clip: text;
  -webkit-text-fill-color: transparent;
}

/* 字标下方一条克制的 Apple 蓝进度扫线 */
.wordmark-progress {
  position: relative;
  z-index: 2;
  width: min(64%, 520px);
  height: 2px;
  margin-top: clamp(8px, 1.8vh, 20px);
  border-radius: var(--radius-sm);
  background: var(--line);
  overflow: hidden;
}

.wordmark-progress__bar {
  display: block;
  width: 34%;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(
    90deg,
    transparent 0%,
    var(--blue) 38%,
    color-mix(in srgb, var(--blue) 58%, var(--surface)) 72%,
    transparent 100%
  );
  transform: translateX(-100%);
  animation: wordmark-progress 4.8s cubic-bezier(0.4, 0, 0.2, 1) infinite;
}

.stage-foot {
  justify-content: flex-start;
  gap: 14px;
  color: var(--text-3);
  font-size: 9.5px;
  letter-spacing: 0.16em;
}

.stage-foot__label {
  flex: none;
}

.stage-foot__label--en {
  color: var(--text-3);
}

.stage-foot__rule {
  flex: 1;
  height: 1px;
  min-width: 24px;
  background: linear-gradient(90deg, var(--line-strong), transparent);
}

/* ============================================================
   右屏 · 身份校验卡片
   ============================================================ */
.auth-panel {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  min-width: 0;
  padding: clamp(22px, 4.4vh, 52px) clamp(22px, 4vw, 64px);
  overflow-x: hidden;
  overflow-y: auto;
  background:
    radial-gradient(
      ellipse 82% 52% at 82% 0%,
      color-mix(in srgb, var(--surface) 55%, transparent) 0%,
      transparent 70%
    ),
    var(--bg);
  border-left: 1px solid var(--line);
}

/* 高不透明度 material：先给出纯 surface 回退，再叠轻微通透与模糊 */
.identity {
  position: relative;
  z-index: 1;
  width: min(420px, 100%);
  padding: clamp(26px, 2.8vw, 38px) clamp(22px, 2.7vw, 36px) clamp(20px, 2.2vw, 28px);
  border-radius: var(--radius-lg);
  border: 1px solid var(--line);
  background: var(--surface);
  background: color-mix(in srgb, var(--surface) 92%, transparent);
  box-shadow: var(--shadow-float);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  backdrop-filter: saturate(180%) blur(20px);
}

@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  .identity {
    background: var(--surface);
  }
}

.identity__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: clamp(22px, 3vh, 30px);
}

.identity__brand {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}

.identity__brand-mark {
  flex: none;
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border-radius: var(--radius-sm);
  background: var(--text);
  color: var(--surface);
  font-family: var(--font);
  font-size: 14px;
  font-weight: 800;
  line-height: 1;
}

.identity__brand-name {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  color: var(--text);
  font-size: 13px;
  font-weight: 650;
  letter-spacing: -0.01em;
  white-space: nowrap;
}

.identity__brand-name em {
  font-style: normal;
  font-weight: 400;
  font-size: 11.5px;
  letter-spacing: 0;
  color: var(--text-3);
}

.status-chip {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 5px 10px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--line);
  background: var(--fill);
  color: var(--text-2);
  font-family: var(--mono);
  font-size: 9.5px;
  font-weight: 600;
  letter-spacing: 0.12em;
  white-space: nowrap;
}

.status-chip__led {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--blue);
  box-shadow: 0 0 0 3px var(--blue-soft);
  animation: led-pulse 2.8s ease-in-out infinite;
}

.identity__title {
  margin: 0;
  font-family: var(--font);
  font-size: clamp(2rem, 2.7vw, 2.5rem);
  font-weight: 700;
  line-height: 1.08;
  letter-spacing: -0.035em;
  color: var(--text);
}

.identity__subtitle {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 12px 0 0;
  font-family: var(--mono);
  font-size: 10.5px;
  font-weight: 500;
  letter-spacing: 0.24em;
  color: var(--text-3);
}

.identity__subtitle::before {
  content: "";
  flex: none;
  width: 18px;
  height: 2px;
  border-radius: 2px;
  background: var(--blue);
}

.identity__desc {
  margin: 14px 0 0;
  color: var(--text-2);
  font-size: 14px;
  line-height: 1.6;
}

.identity__rail {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: clamp(18px, 2.6vh, 24px) 0;
  padding: 12px 0;
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
  font-family: var(--mono);
  color: var(--text-3);
}

.identity__rail-label {
  font-size: 9.5px;
  letter-spacing: 0.12em;
  color: var(--text-3);
  white-space: nowrap;
}

.identity__clock-wrap {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.identity__clock {
  font-size: 12px;
  letter-spacing: 0.04em;
  color: var(--text);
  font-variant-numeric: tabular-nums;
}

.heartbeat {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.heartbeat__wave {
  flex: none;
  width: 58px;
  height: 18px;
  overflow: visible;
}

.heartbeat__track {
  fill: none;
  stroke: var(--line-strong);
  stroke-width: 1.4;
  stroke-linecap: round;
  stroke-linejoin: round;
  vector-effect: non-scaling-stroke;
}

.heartbeat__pulse {
  fill: none;
  stroke: var(--blue);
  stroke-width: 1.6;
  stroke-linecap: round;
  stroke-linejoin: round;
  stroke-dasharray: 38 190;
  stroke-dashoffset: 38;
  vector-effect: non-scaling-stroke;
  animation: heartbeat-trace 3.2s linear infinite;
}

/* ---------- Element Plus：沿用 apple.css tokens，仅补充登录卡片细节 ---------- */
.identity__form {
  margin: 0;
}

.identity__form :deep(.el-form-item) {
  margin-bottom: 18px;
}

.identity__form :deep(.el-form-item__label) {
  width: 100%;
  height: auto;
  margin-bottom: 7px;
  padding: 0;
  justify-content: flex-start;
  line-height: 1.4;
}

.identity__form :deep(.el-form-item.is-required:not(.is-no-asterisk) > .el-form-item__label::before) {
  margin-right: 4px;
  color: var(--text-3);
}

.field-label {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  color: var(--text);
  font-size: 13px;
  font-weight: 600;
  letter-spacing: -0.005em;
}

.field-label__en {
  font-family: var(--mono);
  font-size: 9.5px;
  font-weight: 500;
  letter-spacing: 0.12em;
  color: var(--text-3);
}

.identity__form :deep(.el-input__wrapper) {
  min-height: 46px;
  padding: 1px 14px;
  border-radius: var(--radius-sm);
  background: var(--surface);
  box-shadow: 0 0 0 1px var(--line-strong) inset;
  transition: box-shadow 0.2s ease, background-color 0.2s ease;
}

.identity__form :deep(.el-input__wrapper:hover) {
  box-shadow: 0 0 0 1px var(--text-3) inset;
}

.identity__form :deep(.el-input__wrapper.is-focus) {
  background: var(--surface);
  box-shadow: 0 0 0 2px var(--blue) inset, 0 0 0 4px var(--blue-soft);
}

/* 校验失败后重新聚焦：保留红色错误提示文字，同时让蓝色 focus ring 仍然可见 */
.identity__form :deep(.el-form-item.is-error .el-input__wrapper.is-focus) {
  box-shadow: 0 0 0 2px var(--blue) inset, 0 0 0 4px var(--blue-soft);
}

.identity__form :deep(.el-input__inner) {
  height: 42px;
  color: var(--text);
  font-family: var(--font);
  font-size: 14px;
  letter-spacing: -0.005em;
  caret-color: var(--blue);
  -webkit-text-fill-color: var(--text);
}

.identity__form :deep(.el-input__inner::placeholder) {
  color: var(--text-3);
  -webkit-text-fill-color: var(--text-3);
  opacity: 1;
}

.identity__form :deep(.el-input__inner:-webkit-autofill) {
  -webkit-box-shadow: 0 0 0 1000px var(--surface) inset;
  -webkit-text-fill-color: var(--text);
  caret-color: var(--blue);
  transition: background-color 99999s ease-out 0s;
}

.identity__form :deep(.el-input__suffix),
.identity__form :deep(.el-input__prefix) {
  color: var(--text-3);
}

.identity__form :deep(.el-input__suffix-inner .el-icon) {
  color: var(--text-3);
  font-size: 15px;
}

.identity__form :deep(.el-input__suffix-inner .el-icon:hover) {
  color: var(--text);
}

.identity__form :deep(.el-form-item__error) {
  padding-top: 4px;
  color: var(--red);
  font-size: 12px;
  line-height: 1.35;
}

.auth-captcha {
  display: flex;
  align-items: stretch;
  gap: 10px;
  width: 100%;
}

.auth-captcha :deep(.el-input) {
  flex: 1;
  min-width: 0;
}

.auth-captcha__btn {
  flex: none;
  display: grid;
  place-items: center;
  width: 118px;
  height: 46px;
  padding: 0;
  border-radius: var(--radius-sm);
  border: 1px solid var(--line);
  background: var(--surface-2);
  color: var(--text-3);
  font: inherit;
  font-size: 12px;
  letter-spacing: 0;
  overflow: hidden;
  cursor: pointer;
  transition: border-color 0.2s ease, background-color 0.2s ease;
}

.auth-captcha__btn:hover {
  border-color: var(--line-strong);
  background: var(--fill);
}

.auth-captcha__btn:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 2px;
}

.auth-captcha__btn img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.auth-captcha__empty {
  color: var(--text-3);
}

.identity__options {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 0 0 4px;
}

.identity__options :deep(.el-checkbox) {
  height: auto;
}

.identity__options :deep(.el-checkbox__label) {
  padding-left: 8px;
  color: var(--text-2);
  font-size: 13px;
  font-weight: 400;
  letter-spacing: 0;
}

.identity__options :deep(.el-checkbox__inner) {
  width: 15px;
  height: 15px;
  border-radius: 4px;
  border-color: var(--line-strong);
  background: var(--surface);
}

.identity__options :deep(.el-checkbox__inner:hover) {
  border-color: var(--blue);
}

.identity__options :deep(.el-checkbox__input.is-focus .el-checkbox__inner) {
  border-color: var(--blue);
}

.identity__options :deep(.el-checkbox__input.is-checked .el-checkbox__inner) {
  background: var(--blue);
  border-color: var(--blue);
}

.identity__options :deep(.el-checkbox__input.is-checked .el-checkbox__inner::after) {
  border-color: #fff;
}

.identity__options :deep(.el-checkbox__input.is-checked + .el-checkbox__label) {
  color: var(--text);
}

.identity__alert {
  display: flex;
  gap: 8px;
  margin: 12px 0 0;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid color-mix(in srgb, var(--red) 28%, transparent);
  background: color-mix(in srgb, var(--red) 8%, var(--surface));
  color: var(--red);
  font-size: 12.5px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.auth-actions {
  margin-top: 20px;
}

.auth-submit.el-button {
  width: 100%;
  height: 48px;
  margin: 0;
  padding: 0 18px;
  border-radius: var(--radius);
  font-family: var(--font);
  font-size: 15px;
  font-weight: 600;
  letter-spacing: 0;
  box-shadow: 0 1px 2px color-mix(in srgb, var(--blue) 26%, transparent);
  transition: background-color 0.2s ease, border-color 0.2s ease, box-shadow 0.2s ease,
    transform 0.16s ease;
}

.auth-submit.el-button:hover,
.auth-submit.el-button:focus {
  transform: translateY(-1px);
  box-shadow: 0 8px 20px color-mix(in srgb, var(--blue) 26%, transparent);
}

.auth-submit.el-button:active {
  transform: scale(0.985);
}

.auth-submit.el-button:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 3px;
}

.auth-submit.el-button.is-loading {
  cursor: progress;
  transform: none;
  box-shadow: 0 1px 2px color-mix(in srgb, var(--blue) 26%, transparent);
}

.auth-submit__label {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  line-height: 1;
}

.auth-submit__arrow {
  font-family: var(--mono);
  font-size: 15px;
  font-weight: 500;
  line-height: 1;
  transform: translateY(-0.5px);
  transition: transform 0.2s ease;
}

.auth-submit.el-button:hover .auth-submit__arrow {
  transform: translate(2px, -0.5px);
}

.identity__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 22px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
}

.identity__back {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--blue);
  font-size: 13px;
  font-weight: 500;
  letter-spacing: 0;
  transition: color 0.2s ease, gap 0.2s ease;
}

.identity__back:hover {
  color: var(--blue-hover);
  gap: 9px;
}

.identity__back:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 3px;
  border-radius: 4px;
}

.identity__version {
  font-family: var(--mono);
  font-size: 10.5px;
  letter-spacing: 0.02em;
  color: var(--text-3);
  white-space: nowrap;
}

/* ---------- 动效关键帧（仅轻微漂浮、慢转细环、进度扫线、心跳与呼吸） ---------- */
@keyframes auth-orbit {
  to {
    transform: rotate(360deg);
  }
}

@keyframes auth-float {
  0%,
  100% {
    transform: translateY(-4px);
  }
  50% {
    transform: translateY(5px);
  }
}

@keyframes wordmark-progress {
  0% {
    transform: translateX(-100%);
  }
  100% {
    transform: translateX(295%);
  }
}

@keyframes led-pulse {
  0%,
  100% {
    opacity: 0.55;
  }
  50% {
    opacity: 1;
  }
}

@keyframes heartbeat-trace {
  0% {
    stroke-dashoffset: 40;
  }
  72%,
  100% {
    stroke-dashoffset: -170;
  }
}

/* ---------- 响应式 ---------- */
@media (max-width: 1180px) {
  .identity__brand-name em {
    display: none;
  }
}

@media (max-width: 980px) {
  .auth-screen {
    grid-template-columns: minmax(0, 1fr);
    height: auto;
    min-height: 100vh;
    min-height: 100dvh;
    overflow-x: hidden;
    overflow-y: visible;
  }

  .login-stage {
    min-height: auto;
    padding: 22px 20px 16px;
  }

  .stage-core {
    flex: none;
    gap: 10px;
    padding: clamp(26px, 5vh, 44px) 0 clamp(22px, 4vh, 36px);
  }

  .stage-emblem {
    width: clamp(180px, 40vw, 260px);
  }

  .stage-wordmark {
    font-size: clamp(5.6rem, 28vw, 17rem);
  }

  .wordmark-progress {
    margin-top: 12px;
  }

  .auth-panel {
    overflow: visible;
    padding: clamp(22px, 4.5vh, 40px) 18px clamp(28px, 6vh, 48px);
    border-left: 0;
    border-top: 1px solid var(--line);
  }

  .identity {
    width: min(440px, 100%);
  }
}

@media (max-width: 520px) {
  .stage-top {
    font-size: 9.5px;
    letter-spacing: 0.12em;
  }

  .stage-top__meta,
  .stage-top__brand em {
    display: none;
  }

  .stage-emblem {
    width: clamp(170px, 48vw, 230px);
  }

  .stage-wordmark {
    font-size: clamp(5rem, 30vw, 11rem);
  }

  .stage-foot__label--en {
    display: none;
  }

  .identity {
    padding: 24px 18px 20px;
  }

  .identity__top {
    margin-bottom: 24px;
  }

  .auth-captcha__btn {
    width: 104px;
  }
}

/* 超窄屏（≤360px）：收紧装饰仪表条，避免时钟与心跳标签相贴 */
@media (max-width: 360px) {
  .identity {
    padding-right: 15px;
    padding-left: 15px;
  }

  .identity__rail {
    gap: 8px;
  }

  .heartbeat .identity__rail-label {
    display: none;
  }

  .heartbeat__wave {
    width: 46px;
  }
}

/* ---------- 降级：尊重 prefers-reduced-motion / reduced-transparency ---------- */
@media (prefers-reduced-motion: reduce) {
  .emblem-orbit svg,
  .stage-emblem__float,
  .wordmark-progress__bar,
  .status-chip__led,
  .heartbeat__pulse {
    animation: none !important;
  }

  .wordmark-progress__bar {
    width: 100%;
    transform: none;
    opacity: 0.55;
  }

  .stage-emblem,
  .stage-wordmark {
    transform: none !important;
    transition: none !important;
  }

  .auth-submit.el-button,
  .auth-submit__arrow,
  .identity__back {
    transition: none !important;
  }

  .auth-submit.el-button:hover,
  .auth-submit.el-button:focus {
    transform: none;
  }
}

@media (prefers-reduced-transparency: reduce) {
  .identity {
    background: var(--surface);
    -webkit-backdrop-filter: none;
    backdrop-filter: none;
  }
}
</style>
