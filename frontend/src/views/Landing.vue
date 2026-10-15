<template>
  <div class="landing">
    <!-- 顶部导航 -->
    <header class="nav" :class="{ 'nav-scrolled': scrolled }">
      <div class="nav-inner">
        <div class="nav-logo">
          <svg width="28" height="28" viewBox="0 0 24 24" fill="none">
            <path d="M12 2L4 6v6c0 5 3.5 9.5 8 10 4.5-.5 8-5 8-10V6l-8-4z"
                  stroke="url(#logoGrad)" stroke-width="1.8" fill="none" stroke-linejoin="round"/>
            <path d="M9 12l2 2 4-4" stroke="url(#logoGrad)" stroke-width="2"
                  stroke-linecap="round" stroke-linejoin="round"/>
            <defs>
              <linearGradient id="logoGrad" x1="0" y1="0" x2="1" y2="1">
                <stop offset="0%" stop-color="#00d4ff"/>
                <stop offset="100%" stop-color="#a78bfa"/>
              </linearGradient>
            </defs>
          </svg>
          <span>Sentinel-X</span>
        </div>
        <nav class="nav-links">
          <a href="#features" @click.prevent="scrollTo('features')">核心能力</a>
          <a href="#stack" @click.prevent="scrollTo('stack')">技术栈</a>
          <a href="#about" @click.prevent="scrollTo('about')">关于</a>
        </nav>
        <div class="nav-actions">
          <button class="btn-ghost" @click="$router.push('/login')">登录</button>
          <button class="btn-primary" @click="$router.push('/register')">注册</button>
        </div>
      </div>
    </header>

    <!-- Hero -->
    <section class="hero">
      <div class="hero-bg" aria-hidden="true"></div>
      <div class="hero-grid" aria-hidden="true"></div>
      <div class="hero-scan" aria-hidden="true"></div>
      <div class="hero-content">
        <div class="hero-badge">
          <span class="pulse-dot"></span>
          AI Agent · 自主编排 · 实时思考
        </div>
        <h1 class="hero-title">
          AI 驱动的<span class="gradient-text">自动化渗透测试</span>
        </h1>
        <p class="hero-subtitle">
          Agent 自主编排 · <span class="typing-text">{{ typedText }}</span><span class="cursor-blink">|</span>
        </p>
        <div class="hero-actions">
          <button class="btn-primary btn-lg" @click="$router.push('/login')">
            立即开始
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
              <path d="M3 8h10M9 4l4 4-4 4" stroke="currentColor" stroke-width="1.8"
                    stroke-linecap="round" stroke-linejoin="round"/>
            </svg>
          </button>
          <button class="btn-ghost btn-lg" @click="scrollTo('features')">
            查看演示
          </button>
        </div>
      </div>
      <div class="scroll-hint">
        <svg width="20" height="20" viewBox="0 0 20 20" fill="none">
          <path d="M10 4v12M5 11l5 5 5-5" stroke="currentColor" stroke-width="1.5"
                stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
      </div>
    </section>

    <!-- 核心能力 -->
    <section id="features" class="section features">
      <div class="section-head">
        <span class="section-tag">CORE CAPABILITIES</span>
        <h2 class="section-title">核心能力</h2>
        <p class="section-desc">三层架构，从"看"到"想"到"做"，一次点击完成完整渗透流程</p>
      </div>

      <!-- 能力 1：Agent 编排 -->
      <div class="feature-row">
        <div class="feature-visual">
          <div class="visual-agent">
            <div class="agent-node node-1">🔍 爬虫</div>
            <div class="agent-node node-2">🧠 五维</div>
            <div class="agent-node node-3">📚 知识库</div>
            <div class="agent-core">
              <div class="core-ring"></div>
              <div class="core-ring core-ring-delay"></div>
              <span>AI</span>
            </div>
          </div>
        </div>
        <div class="feature-text">
          <span class="feature-tag">01 / AUTONOMOUS AGENT</span>
          <h3>自主 Agent 编排</h3>
          <p>基于 LLM Function Calling，AI 自主决定调用哪个工具、按什么顺序、何时停止。完整思考过程实时可视。</p>
          <ul class="feature-list">
            <li>LLM 自主决策工具调用序列</li>
            <li>思考过程实时可视化</li>
            <li>支持用户中途干预</li>
            <li>30 步硬兜底防死循环</li>
          </ul>
        </div>
      </div>

      <!-- 能力 2：五维分析 -->
      <div class="feature-row feature-row-reverse">
        <div class="feature-visual">
          <div class="visual-five">
            <div class="five-item"><span class="five-icon">🧠</span><span>开发者思维</span></div>
            <div class="five-item"><span class="five-icon">💭</span><span>心理学</span></div>
            <div class="five-item"><span class="five-icon">🔀</span><span>数据流</span></div>
            <div class="five-item"><span class="five-icon">📜</span><span>JS 逆向</span></div>
            <div class="five-item"><span class="five-icon">🔐</span><span>密码学</span></div>
          </div>
        </div>
        <div class="feature-text">
          <span class="feature-tag">02 / FIVE-DIMENSION ANALYSIS</span>
          <h3>五维一体分析</h3>
          <p>从五个维度交叉验证目标安全态势：开发者思维、心理学、数据流、JS 逆向、密码学。逐维深挖，交叉印证。</p>
          <ul class="feature-list">
            <li>开发者思维画像</li>
            <li>AI 生成代码识别</li>
            <li>黑盒数据流追踪</li>
            <li>JS 业务逻辑审计</li>
            <li>前端加密实现审计</li>
          </ul>
        </div>
      </div>

      <!-- 能力 3：知识库 -->
      <div class="feature-row">
        <div class="feature-visual">
          <div class="visual-kb">
            <div class="kb-query">🔍 payment-logic.md</div>
            <div class="kb-pulse"></div>
            <div class="kb-result">
              <div class="kb-line"></div>
              <div class="kb-line kb-line-short"></div>
              <div class="kb-line"></div>
            </div>
            <div class="kb-score">Score 0.92</div>
          </div>
        </div>
        <div class="feature-text">
          <span class="feature-tag">03 / KNOWLEDGE BASE</span>
          <h3>自进化知识库</h3>
          <p>基于 Qdrant 向量库的 RAG 检索，覆盖漏洞原理、攻击链、修复建议。AI 随时检索权威参考，结论有据可依。</p>
          <ul class="feature-list">
            <li>向量检索 + 混合排序</li>
            <li>漏洞原理 / 攻击链 / 修复</li>
            <li>支持自进化积累</li>
            <li>引用可信来源</li>
          </ul>
        </div>
      </div>
    </section>

    <!-- 技术栈 -->
    <section id="stack" class="section stack">
      <div class="section-head">
        <span class="section-tag">TECH STACK</span>
        <h2 class="section-title">技术栈</h2>
        <p class="section-desc">前后端 + AI 中台 + 安全能力，完整技术闭环</p>
      </div>

      <div class="stack-grid">
        <div class="stack-card">
          <div class="stack-head">
            <span class="stack-icon">🎨</span>
            <h4>前端</h4>
          </div>
          <ul>
            <li>Vue 3 + Composition API</li>
            <li>TypeScript</li>
            <li>Vite</li>
            <li>Element Plus</li>
            <li>Pinia</li>
            <li>ECharts</li>
          </ul>
        </div>
        <div class="stack-card">
          <div class="stack-head">
            <span class="stack-icon">⚙️</span>
            <h4>后端</h4>
          </div>
          <ul>
            <li>Spring Boot 3</li>
            <li>Spring Security + JWT</li>
            <li>MyBatis-Plus</li>
            <li>MySQL 8</li>
            <li>Redis 7</li>
            <li>RabbitMQ</li>
          </ul>
        </div>
        <div class="stack-card">
          <div class="stack-head">
            <span class="stack-icon">🤖</span>
            <h4>AI 中台</h4>
          </div>
          <ul>
            <li>Python 3.11</li>
            <li>FastAPI</li>
            <li>DeepSeek / OpenAI</li>
            <li>Qdrant 向量库</li>
            <li>Multi-Agent 编排</li>
            <li>RAG 知识库</li>
          </ul>
        </div>
        <div class="stack-card">
          <div class="stack-head">
            <span class="stack-icon">🛡️</span>
            <h4>安全能力</h4>
          </div>
          <ul>
            <li>五维一体分析</li>
            <li>自主递归爬虫</li>
            <li>敏感路径探测</li>
            <li>SSE 实时流</li>
            <li>BYOK 模型接入</li>
            <li>攻击链推理</li>
          </ul>
        </div>
      </div>
    </section>

    <!-- 数据指标 -->
    <section id="about" class="section stats-section">
      <div class="stats-grid">
        <div class="stat" v-for="s in stats" :key="s.label">
          <div class="stat-num">
            <span ref="statNumRefs">{{ animatedNums[s.label] ?? 0 }}</span>
            <span class="stat-suffix">{{ s.suffix }}</span>
          </div>
          <div class="stat-label">{{ s.label }}</div>
        </div>
      </div>
    </section>

    <!-- CTA -->
    <section class="cta">
      <div class="cta-card">
        <h2>准备好开启 AI 安全测试了吗？</h2>
        <p>登录即可免费体验完整功能，BYOK 自带模型，费用由你自行承担</p>
        <button class="btn-primary btn-lg" @click="$router.push('/login')">
          免费开始使用
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
            <path d="M3 8h10M9 4l4 4-4 4" stroke="currentColor" stroke-width="1.8"
                  stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
        </button>
      </div>
    </section>

    <!-- Footer -->
    <footer class="footer">
      <div class="footer-inner">
        <div class="footer-brand">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none">
            <path d="M12 2L4 6v6c0 5 3.5 9.5 8 10 4.5-.5 8-5 8-10V6l-8-4z"
                  stroke="url(#logoGrad2)" stroke-width="1.8" fill="none" stroke-linejoin="round"/>
            <defs>
              <linearGradient id="logoGrad2" x1="0" y1="0" x2="1" y2="1">
                <stop offset="0%" stop-color="#00d4ff"/>
                <stop offset="100%" stop-color="#a78bfa"/>
              </linearGradient>
            </defs>
          </svg>
          <span>Sentinel-X</span>
        </div>
        <p class="footer-text">
          Built with ❤️ by Sentinel-X 安全开发团队 · v4.0 · 2026
        </p>
      </div>
    </footer>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted, onBeforeUnmount, nextTick } from 'vue'

const scrolled = ref(false)

// ---------- 打字机副标题 ----------
const fullText = '爬虫 + 五维分析 + 知识库，一次点击完成全流程'
const typedText = ref('')
let typeTimer = null

function startTyping() {
  let i = 0
  const type = () => {
    if (i <= fullText.length) {
      typedText.value = fullText.slice(0, i)
      i++
      typeTimer = setTimeout(type, 60)
    } else {
      // 打完后停留 3 秒再重来
      typeTimer = setTimeout(() => {
        typedText.value = ''
        i = 0
        type()
      }, 4000)
    }
  }
  type()
}

// ---------- 导航滚动状态 ----------
function handleScroll() {
  scrolled.value = window.scrollY > 40
}

// ---------- 锚点平滑滚动 ----------
function scrollTo(id) {
  const el = document.getElementById(id)
  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

// ---------- 数据指标（进入视口时从 0 跳数） ----------
const stats = [
  { label: '微服务', suffix: '', target: 4 },
  { label: '分析维度', suffix: '', target: 5 },
  { label: '核心工具', suffix: '+', target: 8 },
  { label: '知识条目', suffix: '+', target: 100 },
]
const animatedNums = reactive({})
const statNumRefs = ref(null)

let statsObserver = null

function animateStat(label, target) {
  const duration = 1200
  const start = performance.now()
  const step = (now) => {
    const t = Math.min((now - start) / duration, 1)
    // ease-out cubic
    const eased = 1 - Math.pow(1 - t, 3)
    animatedNums[label] = Math.round(target * eased)
    if (t < 1) requestAnimationFrame(step)
    else animatedNums[label] = target
  }
  requestAnimationFrame(step)
}

function setupStatsObserver() {
  const container = document.querySelector('.stats-grid')
  if (!container) return
  statsObserver = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) {
        stats.forEach((s) => animateStat(s.label, s.target))
        statsObserver.disconnect()
      }
    })
  }, { threshold: 0.4 })
  statsObserver.observe(container)
}

// ---------- 元素进入视口淡入 ----------
let revealObserver = null
function setupRevealObserver() {
  revealObserver = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) {
        entry.target.classList.add('is-visible')
        revealObserver.unobserve(entry.target)
      }
    })
  }, { threshold: 0.15, rootMargin: '0px 0px -50px 0px' })

  document.querySelectorAll('.feature-row, .stack-card, .section-head, .cta-card').forEach((el) => {
    el.classList.add('reveal')
    revealObserver.observe(el)
  })
}

onMounted(() => {
  startTyping()
  window.addEventListener('scroll', handleScroll, { passive: true })
  nextTick(() => {
    setupStatsObserver()
    setupRevealObserver()
  })
})

onBeforeUnmount(() => {
  if (typeTimer) clearTimeout(typeTimer)
  window.removeEventListener('scroll', handleScroll)
  if (statsObserver) statsObserver.disconnect()
  if (revealObserver) revealObserver.disconnect()
})
</script>
