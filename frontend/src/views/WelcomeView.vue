<template>
  <div class="welcome">
    <header class="welcome-nav">
      <router-link class="welcome-brand" to="/welcome" aria-label="AIAS 欢迎页">
        <span class="welcome-brand__mark" aria-hidden="true">
          <AiasDragonMark :animated="false" />
        </span>
        <span class="welcome-brand__name">AIAS</span>
        <span class="welcome-brand__sub">安全运营工作台</span>
      </router-link>
      <nav class="welcome-actions" aria-label="快捷入口">
        <router-link class="welcome-link" to="/ai-scan">新建扫描</router-link>
        <router-link class="welcome-link" to="/tasks">任务列表</router-link>
        <router-link v-if="!authed" class="welcome-nav-cta" to="/login">登录</router-link>
        <router-link v-else class="welcome-nav-cta" to="/">打开工作台</router-link>
      </nav>
    </header>

    <main class="welcome-main">
      <section class="welcome-hero" data-test="welcome-entry">
        <div class="welcome-hero__inner">
          <p class="welcome-hero__eyebrow">
            <span class="welcome-hero__dot" aria-hidden="true"></span>
            <span>任务入口</span>
            <i class="welcome-hero__en">Command Entry</i>
          </p>
          <h1 class="welcome-hero__title">欢迎使用 <span class="welcome-hero__brand">AIAS</span></h1>
          <p class="welcome-hero__desc">选择目标并创建扫描任务，或查看已有任务。</p>
          <div class="welcome-entry__actions">
            <router-link class="welcome-cta welcome-cta--primary" to="/ai-scan">
              开始扫描<span class="welcome-cta__arrow" aria-hidden="true">→</span>
            </router-link>
            <router-link class="welcome-cta welcome-cta--ghost" to="/tasks">全部任务</router-link>
            <router-link class="welcome-cta welcome-cta--ghost" to="/reports">报告</router-link>
          </div>
        </div>
      </section>

      <section class="welcome-recent" data-test="welcome-recent" aria-label="最近任务">
        <div class="welcome-recent__head">
          <div class="welcome-recent__title">
            <span class="welcome-recent__glyph" aria-hidden="true"></span>
            <div>
              <h2>最近任务</h2>
              <span class="welcome-recent__en">Recent Tasks</span>
            </div>
          </div>
          <button v-if="authed" type="button" class="welcome-refresh" :disabled="loading" @click="loadRecent">
            <span class="welcome-refresh__icon" aria-hidden="true">↻</span>{{ loading ? '加载中…' : '刷新' }}
          </button>
        </div>

        <div v-if="!authed" class="welcome-state welcome-state--login" data-test="welcome-need-login">
          <span class="welcome-state__icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
              <rect x="5" y="10.5" width="14" height="9.5" rx="2.2" />
              <path d="M8 10.5V7.8a4 4 0 0 1 8 0v2.7" />
              <circle cx="12" cy="15.2" r="1.2" fill="currentColor" stroke="none" />
            </svg>
          </span>
          <p><router-link to="/login">登录</router-link>后查看最近任务。</p>
        </div>
        <div
          v-else-if="loading && !loaded"
          class="welcome-skeleton"
          data-test="welcome-loading"
          aria-label="最近任务加载中"
        >
          <div v-for="i in 3" :key="i" class="welcome-skeleton__row"></div>
        </div>
        <div v-else-if="error" class="welcome-error" role="alert" data-test="welcome-error">
          <span class="welcome-error__text"><i class="welcome-error__dot" aria-hidden="true"></i>{{ error }}</span>
          <button type="button" class="welcome-refresh welcome-refresh--retry" @click="loadRecent">重试</button>
        </div>
        <div v-else-if="!recent.length" class="welcome-state welcome-state--empty" data-test="welcome-empty">
          <span class="welcome-state__icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 5.5v13M5.5 12h13" />
            </svg>
          </span>
          <p>还没有任务，<router-link to="/ai-scan">新建扫描</router-link>。</p>
        </div>
        <ul v-else class="welcome-list" data-test="welcome-list">
          <li v-for="task in recent" :key="task.taskId" class="welcome-task">
            <router-link class="welcome-task__main" :to="`/tasks/${task.taskId}`">
              <strong>{{ task.target || '未命名目标' }}</strong>
              <span class="mono">{{ shortId(task.taskId) }} · {{ task.mode || 'auto' }}</span>
            </router-link>
            <span class="welcome-task__state" :class="`is-${stateKind(task.state)}`">{{ stateLabel(task.state) }}</span>
            <span class="welcome-task__time">{{ relativeTime(task.updatedAt || task.createdAt) }}</span>
          </li>
        </ul>
      </section>
    </main>

    <footer class="welcome-footer">
      <span class="welcome-footer__brand"><i aria-hidden="true"></i>AIAS</span>
      <span class="welcome-footer__version" data-test="welcome-version">版本 v{{ appVersion }} · 构建 {{ buildDate }}</span>
    </footer>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import pkg from '../../package.json'
import AiasDragonMark from '@/components/AiasDragonMark.vue'
import { listTasks } from '@/api/tasks'
import { getAccessToken } from '@/utils/auth'
import { normalizeTaskPage, relativeTime, stateKind, stateLabel } from '@/utils/taskState'

const appVersion = pkg?.version || 'dev'
const injectedBuildDate = typeof __AIAS_BUILD_DATE__ === 'string' ? __AIAS_BUILD_DATE__ : ''
const buildDate = injectedBuildDate || localDate()

const authed = ref(hasSession())
const recent = ref([])
const loading = ref(false)
const loaded = ref(false)
const error = ref('')

function hasSession() {
  try {
    return Boolean(getAccessToken())
  } catch {
    return false
  }
}

function localDate() {
  const now = new Date()
  const month = String(now.getMonth() + 1).padStart(2, '0')
  const day = String(now.getDate()).padStart(2, '0')
  return `${now.getFullYear()}-${month}-${day}`
}

function shortId(id) {
  return String(id || '').slice(0, 8)
}

async function loadRecent() {
  loading.value = true
  error.value = ''
  try {
    const res = await listTasks({ page: 1, size: 5 })
    recent.value = normalizeTaskPage(res?.data, { page: 1, size: 5 }).items
    loaded.value = true
  } catch (e) {
    recent.value = []
    error.value = e?.message || '最近任务加载失败'
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  if (authed.value) loadRecent()
})
</script>

<style scoped>
/* ============================================================
   欢迎页 · Apple-inspired light-first
   只使用 apple.css 的 tokens；深色主题由 html[data-theme="dark"] 自动接管。
   ============================================================ */
.welcome {
  position: relative;
  display: flex;
  flex-direction: column;
  min-height: 100vh;
  min-height: 100dvh;
  overflow-x: hidden;
  color: var(--text);
  font-family: var(--font);
  font-size: 14px;
  line-height: 1.5;
  text-align: left;
  background:
    radial-gradient(
      ellipse 68% 52% at 72% 0%,
      color-mix(in srgb, var(--surface) 82%, transparent) 0%,
      transparent 68%
    ),
    var(--bg);
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
}

.welcome ::selection {
  background: var(--blue-soft);
  color: var(--text);
}

/* ---------- 顶栏 ---------- */
.welcome-nav {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  min-height: 64px;
  padding: 0 max(24px, calc((100vw - 1160px) / 2));
  border-bottom: 1px solid var(--line);
  background: var(--bg);
}

.welcome-brand {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  color: var(--text);
}

.welcome-brand:hover {
  color: var(--text);
}

.welcome-brand:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 4px;
  border-radius: var(--radius-sm);
}

/* 应用图标式品牌标：黑底白龙 / 深色下白底黑龙 */
.welcome-brand__mark {
  display: grid;
  place-items: center;
  flex: none;
  width: 36px;
  height: 36px;
  padding: 4px;
  border-radius: var(--radius-sm);
  background: var(--text);
  color: var(--surface);
}

.welcome-brand__mark :deep(.dragon-mark) {
  width: 100%;
  height: 100%;
  color: var(--surface);
}

.welcome-brand__name {
  color: var(--text);
  font-family: var(--font);
  font-size: 17px;
  font-weight: 700;
  line-height: 1;
  letter-spacing: 0.01em;
}

.welcome-brand__sub {
  padding-left: 12px;
  border-left: 1px solid var(--line-strong);
  color: var(--text-3);
  font-size: 12px;
  letter-spacing: 0;
  white-space: nowrap;
}

.welcome-actions {
  display: flex;
  align-items: center;
  gap: clamp(14px, 2vw, 26px);
}

.welcome-link {
  color: var(--text-2);
  font-size: 13px;
  letter-spacing: 0;
  transition: color 0.2s ease;
}

.welcome-link:hover {
  color: var(--text);
}

.welcome-link:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 4px;
  border-radius: 4px;
}

.welcome-nav-cta {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 34px;
  padding: 0 15px;
  border-radius: var(--radius-sm);
  background: var(--blue);
  color: #fff;
  font-size: 13px;
  font-weight: 500;
  letter-spacing: 0;
  white-space: nowrap;
  transition: background-color 0.2s ease;
}

.welcome-nav-cta:hover {
  background: var(--blue-hover);
  color: #fff;
}

.welcome-nav-cta:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 3px;
}

/* ---------- 主体：左 hero + 右最近任务 ---------- */
.welcome-main {
  flex: 1;
  display: grid;
  grid-template-columns: minmax(0, 1.06fr) minmax(0, 0.94fr);
  align-items: center;
  align-content: center;
  gap: clamp(32px, 5vw, 72px);
  width: min(1160px, 100%);
  margin: 0 auto;
  padding: clamp(40px, 7vh, 88px) clamp(20px, 4vw, 48px) clamp(40px, 7vh, 76px);
}

.welcome-hero {
  position: relative;
  min-width: 0;
  padding: 4px 0 8px;
}

.welcome-hero__inner {
  position: relative;
  z-index: 1;
}

.welcome-hero__eyebrow {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 0 0 20px;
  color: var(--blue);
  font-size: 13px;
  font-weight: 600;
  line-height: 1;
  letter-spacing: 0;
}

.welcome-hero__dot {
  flex: none;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--blue);
  box-shadow: 0 0 0 3px var(--blue-soft);
}

.welcome-hero__en {
  font-family: var(--mono);
  font-size: 10px;
  font-style: normal;
  font-weight: 500;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--text-3);
}

.welcome-hero__title {
  margin: 0;
  font-family: var(--font);
  font-size: clamp(2.75rem, 5.2vw, 4.6rem);
  font-weight: 700;
  line-height: 1.06;
  letter-spacing: -0.045em;
  color: var(--text);
}

.welcome-hero__brand {
  color: var(--blue);
}

.welcome-hero__desc {
  margin: 20px 0 0;
  max-width: 30em;
  color: var(--text-2);
  font-size: clamp(15px, 1.25vw, 17px);
  line-height: 1.7;
  letter-spacing: -0.005em;
}

.welcome-entry__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin-top: clamp(28px, 4vh, 38px);
}

.welcome-cta {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 48px;
  padding: 0 24px;
  border-radius: var(--radius);
  font-family: var(--font);
  font-size: 14px;
  font-weight: 600;
  letter-spacing: 0;
  white-space: nowrap;
  transition: background-color 0.2s ease, border-color 0.2s ease, color 0.2s ease,
    box-shadow 0.2s ease, transform 0.16s ease;
}

.welcome-cta:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 3px;
}

.welcome-cta--primary {
  padding: 0 26px;
  background: var(--blue);
  color: #fff;
  box-shadow: 0 1px 2px color-mix(in srgb, var(--blue) 26%, transparent);
}

.welcome-cta--primary:hover {
  background: var(--blue-hover);
  color: #fff;
  box-shadow: 0 8px 20px color-mix(in srgb, var(--blue) 24%, transparent);
  transform: translateY(-1px);
}

.welcome-cta--primary:active {
  transform: scale(0.985);
}

.welcome-cta__arrow {
  font-family: var(--mono);
  font-size: 15px;
  line-height: 1;
  transform: translateY(-0.5px);
  transition: transform 0.2s ease;
}

.welcome-cta--primary:hover .welcome-cta__arrow {
  transform: translate(2px, -0.5px);
}

.welcome-cta--ghost {
  border: 1px solid var(--line-strong);
  background: var(--surface);
  color: var(--text);
  box-shadow: var(--shadow);
}

.welcome-cta--ghost:hover {
  border-color: var(--text-3);
  background: var(--surface-2);
  color: var(--text);
  transform: translateY(-1px);
}

.welcome-cta--ghost:active {
  transform: scale(0.985);
}

/* ---------- 最近任务：高不透明度 surface material + 纯白回退 ---------- */
.welcome-recent {
  position: relative;
  min-width: 0;
  padding: clamp(22px, 2.6vw, 30px);
  border-radius: var(--radius-lg);
  border: 1px solid var(--line);
  background: var(--surface);
  background: color-mix(in srgb, var(--surface) 90%, transparent);
  box-shadow: var(--shadow-float);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  backdrop-filter: saturate(180%) blur(20px);
}

@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  .welcome-recent {
    background: var(--surface);
  }
}

.welcome-recent__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 18px;
}

.welcome-recent__title {
  display: flex;
  align-items: center;
  gap: 11px;
  min-width: 0;
}

.welcome-recent__glyph {
  position: relative;
  flex: none;
  width: 32px;
  height: 32px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--line);
  background: var(--surface-2);
}

.welcome-recent__glyph::before {
  content: "";
  position: absolute;
  inset: 8px;
  border-radius: 50%;
  border: 1.5px solid var(--blue);
  opacity: 0.75;
}

.welcome-recent__glyph::after {
  content: "";
  position: absolute;
  left: 50%;
  top: 50%;
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--blue);
  transform: translate(-50%, -50%);
}

.welcome-recent h2 {
  margin: 0;
  font-family: var(--font);
  font-size: 17px;
  font-weight: 650;
  line-height: 1.2;
  letter-spacing: -0.015em;
  color: var(--text);
}

.welcome-recent__en {
  display: block;
  margin-top: 4px;
  font-family: var(--mono);
  font-size: 9px;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--text-3);
}

.welcome-refresh {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 32px;
  padding: 0 11px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--text-2);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  letter-spacing: 0;
  cursor: pointer;
  transition: background-color 0.2s ease, border-color 0.2s ease, color 0.2s ease;
}

.welcome-refresh:hover:not(:disabled) {
  border-color: var(--line-strong);
  background: var(--fill);
  color: var(--text);
}

.welcome-refresh:disabled {
  opacity: 0.5;
  cursor: default;
}

.welcome-refresh:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 2px;
}

.welcome-refresh__icon {
  display: inline-block;
  font-size: 13px;
  line-height: 1;
}

/* ---------- 真实状态：未登录 / 加载 / 错误 / 空态 / 列表 ---------- */
.welcome-state {
  margin: 0;
  color: var(--text-2);
  font-size: 13.5px;
  line-height: 1.7;
}

.welcome-state--login,
.welcome-state--empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  min-height: 188px;
  padding: 26px 14px 22px;
  text-align: center;
  border-radius: var(--radius);
  border: 1px solid var(--line);
  background: var(--surface-2);
}

.welcome-state__icon {
  display: grid;
  place-items: center;
  width: 48px;
  height: 48px;
  border-radius: 50%;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--text-2);
  box-shadow: var(--shadow);
}

.welcome-state__icon svg {
  width: 22px;
  height: 22px;
}

.welcome-state p {
  margin: 0;
}

.welcome-state a {
  color: var(--blue);
  font-weight: 500;
  transition: color 0.2s ease;
}

.welcome-state a:hover {
  color: var(--blue-hover);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.welcome-state a:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 3px;
  border-radius: 3px;
}

.welcome-skeleton {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.welcome-skeleton__row {
  height: 62px;
  border-radius: var(--radius);
  background: var(--fill);
  animation: welcome-pulse 1.5s ease-in-out infinite;
}

.welcome-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 14px 14px 14px 16px;
  border-radius: var(--radius);
  border: 1px solid color-mix(in srgb, var(--red) 26%, transparent);
  background: color-mix(in srgb, var(--red) 7%, var(--surface));
  color: var(--red);
  font-size: 13px;
  line-height: 1.6;
}

.welcome-error__text {
  display: inline-flex;
  align-items: flex-start;
  gap: 9px;
  min-width: 0;
  overflow-wrap: anywhere;
}

.welcome-error__dot {
  flex: none;
  width: 7px;
  height: 7px;
  margin-top: 7px;
  border-radius: 50%;
  background: var(--red);
}

.welcome-error .welcome-refresh--retry {
  border-color: color-mix(in srgb, var(--red) 26%, transparent);
  background: var(--surface);
  color: var(--red);
}

.welcome-error .welcome-refresh--retry:hover {
  border-color: var(--red);
  background: var(--surface);
  color: var(--red);
}

.welcome-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.welcome-task {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 12px;
  padding: 13px 14px;
  border-radius: var(--radius);
  border: 1px solid var(--line);
  background: var(--surface-2);
  transition: border-color 0.2s ease, background-color 0.2s ease;
}

.welcome-task:hover {
  border-color: var(--line-strong);
  background: var(--fill);
}

.welcome-task__main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  color: var(--text);
}

.welcome-task__main:hover {
  color: var(--text);
}

.welcome-task__main:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: 3px;
  border-radius: 5px;
}

.welcome-task__main strong {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text);
  font-size: 13.5px;
  font-weight: 600;
  letter-spacing: -0.005em;
}

.welcome-task__main span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-3);
  font-size: 11px;
  letter-spacing: 0.01em;
}

.welcome-task__state {
  flex: none;
  justify-self: start;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border-radius: var(--radius-sm);
  background: var(--fill);
  color: var(--text-2);
  font-size: 11.5px;
  font-weight: 500;
  line-height: 1.5;
  white-space: nowrap;
}

.welcome-task__state::before {
  content: "";
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--text-3);
}

.welcome-task__state.is-done::before {
  background: var(--green);
}

.welcome-task__state.is-failed::before {
  background: var(--red);
}

.welcome-task__state.is-running::before {
  background: var(--blue);
}

.welcome-task__state.is-waiting::before {
  background: var(--orange);
}

.welcome-task__time {
  flex: none;
  color: var(--text-3);
  font-family: var(--mono);
  font-size: 11px;
  letter-spacing: 0;
  white-space: nowrap;
}

/* ---------- 页脚 ---------- */
.welcome-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  width: min(1160px, 100%);
  margin: 0 auto;
  padding: 20px clamp(20px, 4vw, 48px) 28px;
  border-top: 1px solid var(--line);
  color: var(--text-3);
  font-size: 12px;
}

.welcome-footer__brand {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--text-2);
  font-family: var(--font);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0;
}

.welcome-footer__brand i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--blue);
}

.welcome-footer__version {
  font-family: var(--mono);
  font-size: 11px;
  letter-spacing: 0;
  color: var(--text-3);
}

@keyframes welcome-pulse {
  50% {
    opacity: 0.55;
  }
}

/* ---------- 响应式 ---------- */
@media (max-width: 900px) {
  .welcome-main {
    grid-template-columns: minmax(0, 1fr);
    align-content: start;
    gap: 28px;
    padding: clamp(30px, 5vh, 48px) 20px 36px;
  }

  .welcome-hero {
    padding: 2px 0 0;
  }

  .welcome-recent {
    padding: 22px 18px;
  }
}

@media (max-width: 640px) {
  .welcome-nav {
    min-height: 58px;
    gap: 12px;
    padding: 0 18px;
  }

  .welcome-link {
    display: none;
  }

  .welcome-brand__mark {
    width: 34px;
    height: 34px;
  }

  .welcome-brand__name {
    font-size: 16px;
  }

  .welcome-main {
    gap: 24px;
    padding: 30px 18px 32px;
  }

  .welcome-hero__eyebrow {
    gap: 9px;
    margin-bottom: 16px;
  }

  .welcome-hero__title {
    font-size: clamp(2.2rem, 10vw, 2.9rem);
  }

  .welcome-hero__desc {
    margin-top: 16px;
    font-size: 15px;
  }

  .welcome-entry__actions {
    gap: 10px;
    margin-top: 26px;
  }

  .welcome-cta {
    flex: 1 1 auto;
    height: 46px;
    padding: 0 18px;
    font-size: 14px;
  }

  .welcome-cta--primary {
    flex-basis: 100%;
    padding: 0 22px;
  }

  .welcome-recent {
    padding: 20px 16px;
  }

  .welcome-task {
    grid-template-columns: minmax(0, 1fr) auto;
    row-gap: 9px;
    padding: 13px 12px;
  }

  .welcome-task__main {
    grid-column: 1 / -1;
  }

  .welcome-task:hover {
    border-color: var(--line);
    background: var(--surface-2);
  }

  .welcome-footer {
    padding: 18px 18px 24px;
  }
}

@media (max-width: 390px) {
  .welcome-brand__sub {
    display: none;
  }

  .welcome-cta {
    flex: 1 1 calc(50% - 5px);
  }

  .welcome-cta--primary {
    flex-basis: 100%;
  }
}

/* ---------- 降级：尊重 prefers-reduced-motion / reduced-transparency ---------- */
@media (prefers-reduced-motion: reduce) {
  .welcome-skeleton__row {
    animation: none !important;
  }

  .welcome-cta,
  .welcome-cta__arrow,
  .welcome-link,
  .welcome-nav-cta,
  .welcome-task,
  .welcome-refresh,
  .welcome-state a {
    transition: none !important;
  }

  .welcome-cta--primary:hover,
  .welcome-cta--ghost:hover {
    transform: none;
  }

  .welcome-cta--primary:hover .welcome-cta__arrow {
    transform: translateY(-0.5px);
  }
}

@media (prefers-reduced-transparency: reduce) {
  .welcome-recent {
    background: var(--surface);
    -webkit-backdrop-filter: none;
    backdrop-filter: none;
  }
}
</style>
