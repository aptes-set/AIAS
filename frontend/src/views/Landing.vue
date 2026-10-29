<template>
  <div class="landing">
    <a class="lp-skip" href="#main">跳到主要内容</a>

    <!-- ===================== 顶部导航 ===================== -->
    <header class="lp-nav" :class="{ 'is-scrolled': scrolled }">
      <div class="lp-nav-inner">
        <a
          class="lp-logo"
          href="#main"
          aria-label="Sentinel-X，返回页面顶部"
          @click.prevent="scrollToId('main')"
        >
          <span class="lp-logo-mark" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none">
              <path
                d="M12 2.6 4.6 6.2v5.6c0 4.6 3.1 8.6 7.4 9.6 4.3-1 7.4-5 7.4-9.6V6.2L12 2.6Z"
                stroke="currentColor"
                stroke-width="1.6"
                stroke-linejoin="round"
              />
              <path
                d="m8.9 11.9 2.1 2.1 4.1-4.2"
                stroke="currentColor"
                stroke-width="1.8"
                stroke-linecap="round"
                stroke-linejoin="round"
              />
            </svg>
          </span>
          <span class="lp-logo-text">Sentinel-X</span>
        </a>

        <nav class="lp-nav-links" aria-label="主导航">
          <a
            v-for="item in navLinks"
            :key="item.id"
            :href="'#' + item.id"
            :class="{ 'is-active': activeSection === item.id }"
            :aria-label="'跳转到' + item.label + '区块'"
            :aria-current="activeSection === item.id ? 'true' : undefined"
            @click.prevent="scrollToId(item.id)"
          >
            {{ item.label }}
          </a>
        </nav>

        <div class="lp-nav-actions">
          <button
            type="button"
            class="lp-btn lp-btn-text lp-nav-login"
            aria-label="登录 Sentinel-X"
            @click="go('/login')"
          >
            登录
          </button>
          <button
            type="button"
            class="lp-btn lp-btn-primary lp-btn-sm"
            aria-label="免费注册 Sentinel-X 账号"
            @click="go('/register')"
          >
            免费注册
          </button>
          <button
            type="button"
            class="lp-menu-btn"
            :aria-expanded="mobileOpen ? 'true' : 'false'"
            aria-controls="lp-mobile-menu"
            :aria-label="mobileOpen ? '关闭导航菜单' : '打开导航菜单'"
            @click="mobileOpen = !mobileOpen"
          >
            <el-icon :size="20" aria-hidden="true">
              <Close v-if="mobileOpen" />
              <Menu v-else />
            </el-icon>
          </button>
        </div>
      </div>

      <transition name="lp-drop">
        <nav
          v-show="mobileOpen"
          id="lp-mobile-menu"
          class="lp-mobile"
          aria-label="移动端导航"
        >
          <a
            v-for="item in navLinks"
            :key="item.id"
            :href="'#' + item.id"
            :aria-label="'跳转到' + item.label + '区块'"
            @click.prevent="handleMobileNav(item.id)"
          >
            {{ item.label }}
            <el-icon :size="14" aria-hidden="true"><ArrowRight /></el-icon>
          </a>
          <div class="lp-mobile-actions">
            <button
              type="button"
              class="lp-btn lp-btn-ghost"
              aria-label="登录 Sentinel-X"
              @click="handleMobileNav(null, '/login')"
            >
              登录
            </button>
            <button
              type="button"
              class="lp-btn lp-btn-primary"
              aria-label="免费注册 Sentinel-X 账号"
              @click="handleMobileNav(null, '/register')"
            >
              免费注册
            </button>
          </div>
        </nav>
      </transition>
    </header>

    <main id="main">
      <!-- ===================== Hero ===================== -->
      <section class="lp-hero" aria-labelledby="hero-title">
        <div class="lp-hero-bg" aria-hidden="true">
          <div class="lp-hero-grid"></div>
          <div class="lp-hero-glow lp-hero-glow-a"></div>
          <div class="lp-hero-glow lp-hero-glow-b"></div>
        </div>

        <div class="lp-hero-inner">
          <div class="lp-hero-copy">
            <span class="lp-badge">
              <span class="lp-badge-dot" aria-hidden="true"></span>
              AI-DRIVEN PENETRATION TESTING
              <span class="lp-badge-sep" aria-hidden="true"></span>
              <span class="lp-badge-ver">v4.0</span>
            </span>

            <h1 id="hero-title" class="lp-hero-title">
              AI 驱动的<br />
              <span class="lp-hero-title-accent">自动化渗透测试</span>平台
            </h1>

            <p class="lp-hero-lead">
              以确定性规则为底座，Agent 自主编排 CP-1~CP-8 能力，完成从资产建模、漏洞验证到证据输出的完整闭环。
            </p>
            <p class="lp-hero-lead lp-hero-lead-sub">
              支持离线部署与 BYOK，让每一次测试都可复现、可审计、可交付。
            </p>

            <div class="lp-hero-actions">
              <button
                type="button"
                class="lp-btn lp-btn-primary lp-btn-lg"
                @click="go('/register')"
              >
                开始使用
                <el-icon :size="16" aria-hidden="true"><ArrowRight /></el-icon>
              </button>
              <button
                type="button"
                class="lp-btn lp-btn-ghost lp-btn-lg"
                @click="scrollToId('capabilities')"
              >
                查看能力
              </button>
            </div>

            <p class="lp-hero-note">免费注册 · 私有化部署 · 不绑定支付方式</p>

            <ul class="lp-trust" aria-label="平台关键特性">
              <li v-for="badge in trustBadges" :key="badge.label">
                <el-icon :size="14" aria-hidden="true">
                  <component :is="badge.icon" />
                </el-icon>
                {{ badge.label }}
              </li>
            </ul>
          </div>

          <!-- 纯 CSS 产品示意，不承载信息，避免读屏重复 -->
          <div class="lp-hero-visual">
            <div class="lp-console" aria-hidden="true">
              <div class="lp-console-top">
                <span class="lp-dots"><i></i><i></i><i></i></span>
                <span class="lp-console-title">SESSION / SX-2048</span>
                <span class="lp-console-status"><i></i>AUTHORIZED</span>
              </div>

              <div class="lp-console-body">
                <div class="lp-console-target">
                  <span class="lp-console-label">TARGET</span>
                  <code>https://app.example.com</code>
                  <span class="lp-console-scope">IN SCOPE</span>
                </div>

                <div class="lp-console-progress">
                  <div class="lp-console-progress-head">
                    <span>攻击面覆盖</span>
                    <b>68%</b>
                  </div>
                  <div class="lp-console-bar"><i style="width: 68%"></i></div>
                </div>

                <div class="lp-console-steps">
                  <div class="lp-cstep is-done">
                    <span class="lp-cstep-icon"><el-icon :size="11"><Check /></el-icon></span>
                    <div class="lp-cstep-text">
                      <b>资产建模</b>
                      <span>128 assets · 34 endpoints</span>
                    </div>
                    <em>DONE</em>
                  </div>
                  <div class="lp-cstep is-done">
                    <span class="lp-cstep-icon"><el-icon :size="11"><Check /></el-icon></span>
                    <div class="lp-cstep-text">
                      <b>协议探测</b>
                      <span>HTTP · WebSocket · gRPC</span>
                    </div>
                    <em>DONE</em>
                  </div>
                  <div class="lp-cstep is-live">
                    <span class="lp-cstep-icon"><i class="lp-cstep-pulse"></i></span>
                    <div class="lp-cstep-text">
                      <b>分支验证</b>
                      <span>CP-4 越权 · 双账号对照</span>
                    </div>
                    <em>RUNNING</em>
                  </div>
                  <div class="lp-cstep is-wait">
                    <span class="lp-cstep-icon"><i class="lp-cstep-dot"></i></span>
                    <div class="lp-cstep-text">
                      <b>CVE 情报匹配</b>
                      <span>416,408 条离线库</span>
                    </div>
                    <em>QUEUED</em>
                  </div>
                </div>

                <div class="lp-console-findings">
                  <div class="lp-finding">
                    <span class="lp-sev lp-sev-high">HIGH</span>
                    <b>越权访问</b>
                    <code>2 confirmed</code>
                  </div>
                  <div class="lp-finding">
                    <span class="lp-sev lp-sev-med">MED</span>
                    <b>信息泄露</b>
                    <code>1 confirmed</code>
                  </div>
                </div>
              </div>

              <div class="lp-console-foot">
                <span>EVIDENCE CHAIN</span>
                <code>sha256:9f2c…a71</code>
                <span>12:04:33</span>
              </div>
            </div>
          </div>
        </div>
      </section>

      <!-- ===================== 数据条 ===================== -->
      <section class="lp-stats" aria-label="平台数据">
        <div class="lp-stats-inner">
          <div
            v-for="stat in stats"
            :key="stat.label"
            class="lp-stat"
            :aria-label="stat.aria"
          >
            <div class="lp-stat-value" aria-hidden="true">
              <template v-if="stat.static">{{ stat.static }}</template>
              <template v-else>{{ formatNumber(counts[stat.key]) }}</template>
              <span v-if="stat.suffix" class="lp-stat-suffix">{{ stat.suffix }}</span>
              <span v-if="stat.unit" class="lp-stat-unit">{{ stat.unit }}</span>
            </div>
            <div class="lp-stat-label">{{ stat.label }}</div>
            <div class="lp-stat-note">{{ stat.note }}</div>
          </div>
        </div>
      </section>

      <!-- ===================== 能力矩阵 ===================== -->
      <section id="capabilities" class="lp-section" aria-labelledby="capabilities-title">
        <div class="lp-container">
          <div class="lp-section-head" data-reveal>
            <div class="lp-head-main">
              <span class="lp-eyebrow">CAPABILITY MATRIX</span>
              <h2 id="capabilities-title" class="lp-h2">八项核心能力，覆盖完整攻击面</h2>
            </div>
            <div class="lp-head-side">
              <p>
                CP-1 至 CP-8 由同一编排引擎调度：先建模、再探测、后验证。每项能力可独立启用，也可按项目策略组合。
              </p>
              <div class="lp-head-meta">
                <span>8 CAPABILITIES</span>
                <span class="lp-meta-dot" aria-hidden="true"></span>
                <span>可组合 / 可观测 / 可复现</span>
              </div>
            </div>
          </div>

          <div class="lp-cap-grid">
            <article
              v-for="(cap, index) in capabilities"
              :key="cap.code"
              class="lp-cap-card"
              data-reveal
              :style="{ '--d': (index % 4) * 55 + 'ms' }"
            >
              <div class="lp-cap-top">
                <span class="lp-cap-code">{{ cap.code }}</span>
                <span class="lp-cap-icon" aria-hidden="true">
                  <el-icon :size="19"><component :is="cap.icon" /></el-icon>
                </span>
              </div>
              <h3 class="lp-cap-title">
                {{ cap.title }}
                <span class="lp-cap-en">{{ cap.en }}</span>
              </h3>
              <p class="lp-cap-desc">{{ cap.desc }}</p>
              <ul class="lp-cap-tags" :aria-label="cap.title + '的要点'">
                <li v-for="tag in cap.tags" :key="tag">{{ tag }}</li>
              </ul>
            </article>
          </div>
        </div>
      </section>

      <!-- ===================== 架构 ===================== -->
      <section
        id="architecture"
        class="lp-section lp-section-tinted"
        aria-labelledby="architecture-title"
      >
        <div class="lp-container">
          <div class="lp-section-head" data-reveal>
            <div class="lp-head-main">
              <span class="lp-eyebrow">SYSTEM ARCHITECTURE</span>
              <h2 id="architecture-title" class="lp-h2">五层架构，控制面与执行面解耦</h2>
            </div>
            <div class="lp-head-side">
              <p>
                从接入到数据，每一层只暴露必要的契约。AI 中台不直接触达数据层，执行引擎在沙箱内运行，任务与证据全程可追踪。
              </p>
              <div class="lp-head-meta">
                <span>5 LAYERS</span>
                <span class="lp-meta-dot" aria-hidden="true"></span>
                <span>可独立水平扩展</span>
              </div>
            </div>
          </div>

          <div class="lp-arch">
            <div class="lp-arch-stack" data-reveal>
              <div
                v-for="(layer, index) in layers"
                :key="layer.code"
                class="lp-arch-item"
              >
                <div class="lp-arch-row">
                  <span class="lp-arch-index">{{ layer.code }}</span>
                  <div class="lp-arch-body">
                    <div class="lp-arch-head">
                      <h3>{{ layer.name }}</h3>
                      <span class="lp-arch-tech">{{ layer.tech }}</span>
                    </div>
                    <p>{{ layer.desc }}</p>
                    <ul class="lp-arch-tags">
                      <li v-for="tag in layer.tags" :key="tag">{{ tag }}</li>
                    </ul>
                  </div>
                </div>

                <div
                  v-if="index < layers.length - 1"
                  class="lp-arch-flow"
                  aria-hidden="true"
                >
                  <span class="lp-arch-line"></span>
                  <span class="lp-arch-flow-label">
                    {{ flows[index].label }}
                    <em>{{ flows[index].desc }}</em>
                  </span>
                </div>
              </div>
            </div>

            <aside class="lp-arch-side" aria-label="数据流与部署边界">
              <div class="lp-panel" data-reveal>
                <h3 class="lp-panel-title">数据流向</h3>
                <ul class="lp-flow-list">
                  <li><span>控制流</span><code>HTTPS → REST → Task</code></li>
                  <li><span>模型流</span><code>BYOK → Gateway → Agent</code></li>
                  <li><span>证据流</span><code>Req/Res → Hash → Report</code></li>
                </ul>
              </div>

              <div class="lp-panel" data-reveal>
                <h3 class="lp-panel-title">部署边界</h3>
                <p class="lp-panel-text">
                  CVE 库、向量库与模型端点全部落在你的网络边界内；离线模式下不依赖任何公网服务。
                </p>
                <div class="lp-chip-row">
                  <span>单机 Compose</span>
                  <span>私有云 K8s</span>
                  <span>纯离线</span>
                </div>
              </div>

              <div class="lp-panel lp-panel-accent" data-reveal>
                <span class="lp-panel-icon" aria-hidden="true">
                  <el-icon :size="16"><Lock /></el-icon>
                </span>
                <div>
                  <b>默认零外联</b>
                  <span>模型、CVE 库与向量库均本地化</span>
                </div>
              </div>
            </aside>
          </div>
        </div>
      </section>

      <!-- ===================== 工作流 ===================== -->
      <section id="workflow" class="lp-section" aria-labelledby="workflow-title">
        <div class="lp-container">
          <div class="lp-section-head" data-reveal>
            <div class="lp-head-main">
              <span class="lp-eyebrow">WORKFLOW</span>
              <h2 id="workflow-title" class="lp-h2">四步闭环，从资产到可复核报告</h2>
            </div>
            <div class="lp-head-side">
              <p>
                每一步都有明确输入与产出。任务可暂停、可回看、可断点续跑，不必从头再跑一遍扫描。
              </p>
              <div class="lp-head-meta">
                <span>4 STEPS</span>
                <span class="lp-meta-dot" aria-hidden="true"></span>
                <span>人工可介入</span>
              </div>
            </div>
          </div>

          <ol class="lp-steps">
            <li
              v-for="(step, index) in steps"
              :key="step.no"
              class="lp-step"
              data-reveal
              :style="{ '--d': index * 70 + 'ms' }"
            >
              <div class="lp-step-top">
                <span class="lp-step-no">{{ step.no }}</span>
                <span class="lp-step-line" aria-hidden="true"></span>
              </div>
              <span class="lp-step-en">{{ step.en }}</span>
              <h3>{{ step.title }}</h3>
              <p>{{ step.desc }}</p>
              <span class="lp-step-meta">{{ step.meta }}</span>
            </li>
          </ol>

          <div class="lp-workflow-foot" data-reveal>
            <span class="lp-foot-item">平均单任务耗时 <b>12–40 min</b></span>
            <span class="lp-foot-sep" aria-hidden="true"></span>
            <span class="lp-foot-item">支持断点续跑</span>
            <span class="lp-foot-sep" aria-hidden="true"></span>
            <span class="lp-foot-item">证据自动归档</span>
            <span class="lp-foot-sep" aria-hidden="true"></span>
            <span class="lp-foot-item">结论可人工复核</span>
          </div>
        </div>
      </section>

      <!-- ===================== 差异化优势 ===================== -->
      <section
        id="advantages"
        class="lp-section lp-section-tinted"
        aria-labelledby="advantages-title"
      >
        <div class="lp-container">
          <div class="lp-section-head" data-reveal>
            <div class="lp-head-main">
              <span class="lp-eyebrow">WHY SENTINEL-X</span>
              <h2 id="advantages-title" class="lp-h2">为工程化而设计，而不是为演示而设计</h2>
            </div>
            <div class="lp-head-side">
              <p>
                安全团队需要的是可复现的结论、可控的成本和可审计的过程。这四件事决定了平台的基础结构。
              </p>
            </div>
          </div>

          <div class="lp-adv-list">
            <article
              v-for="(adv, index) in advantages"
              :key="adv.title"
              class="lp-adv-row"
              :class="{ 'is-reverse': index % 2 === 1 }"
              data-reveal
            >
              <div class="lp-adv-text">
                <span class="lp-eyebrow">{{ adv.eyebrow }}</span>
                <h3>{{ adv.title }}</h3>
                <p>{{ adv.desc }}</p>
                <ul class="lp-points">
                  <li v-for="point in adv.points" :key="point">
                    <el-icon :size="13" aria-hidden="true"><Check /></el-icon>
                    {{ point }}
                  </li>
                </ul>
              </div>

              <div class="lp-adv-visual">
                <!-- 确定性优先 -->
                <div v-if="adv.visual === 'decision'" class="lp-visual lp-visual-decision">
                  <div class="lp-visual-head">
                    <span>判定引擎</span>
                    <span class="lp-chip lp-chip-ok">VERIFIED</span>
                  </div>
                  <div class="lp-meter">
                    <div class="lp-meter-head"><span>确定性规则</span><b>84%</b></div>
                    <div class="lp-bar"><i style="width: 84%"></i></div>
                  </div>
                  <div class="lp-meter">
                    <div class="lp-meter-head"><span>LLM 兜底</span><b>16%</b></div>
                    <div class="lp-bar lp-bar-alt"><i style="width: 16%"></i></div>
                  </div>
                  <div class="lp-verdict">
                    <el-icon :size="17" aria-hidden="true"><CircleCheck /></el-icon>
                    <div>
                      <b>可利用 · 置信度 0.96</b>
                      <span>已通过二次验证，附请求 / 响应证据</span>
                    </div>
                  </div>
                  <div class="lp-visual-foot">SAME INPUT → SAME VERDICT</div>
                </div>

                <!-- BYOK 成本 -->
                <div v-else-if="adv.visual === 'cost'" class="lp-visual lp-visual-cost">
                  <div class="lp-visual-head">
                    <span>模型成本</span>
                    <span class="lp-chip">BYOK</span>
                  </div>
                  <div class="lp-key-row">
                    <span>API KEY</span>
                    <code>sk-••••••••••••7f3a</code>
                  </div>
                  <div class="lp-cost-row">
                    <div><span>本任务消耗</span><b>¥0.42</b></div>
                    <div><span>预算上限</span><b>¥50.00</b></div>
                  </div>
                  <div class="lp-spark" aria-hidden="true">
                    <i
                      v-for="(height, barIndex) in costBars"
                      :key="barIndex"
                      :style="{ height: height + '%' }"
                    ></i>
                  </div>
                  <div class="lp-visual-foot">COST STAYS IN YOUR ACCOUNT</div>
                </div>

                <!-- 离线私有化 -->
                <div v-else-if="adv.visual === 'offline'" class="lp-visual lp-visual-offline">
                  <div class="lp-visual-head">
                    <span>部署边界</span>
                    <span class="lp-chip lp-chip-ok">0 出站</span>
                  </div>
                  <div class="lp-boundary">
                    <div class="lp-boundary-label">YOUR NETWORK BOUNDARY</div>
                    <div class="lp-node-row">
                      <span>Browser</span><i>→</i>
                      <span>Nginx</span><i>→</i>
                      <span>App</span><i>→</i>
                      <span>AI</span><i>→</i>
                      <span>DB</span>
                    </div>
                    <div class="lp-boundary-note">模型 · CVE 库 · 向量库 均在内网</div>
                  </div>
                  <div class="lp-deploy-row">
                    <span>单机 Compose</span>
                    <span>私有云 K8s</span>
                    <span>纯离线包</span>
                  </div>
                  <div class="lp-visual-foot">NO PUBLIC EGRESS BY DEFAULT</div>
                </div>

                <!-- 攻击链与证据链 -->
                <div v-else class="lp-visual lp-visual-chain">
                  <div class="lp-visual-head">
                    <span>攻击链</span>
                    <span class="lp-chip lp-chip-danger">2 HIGH</span>
                  </div>
                  <ol class="lp-chain">
                    <li>
                      <span class="lp-chain-dot" aria-hidden="true"></span>
                      <div><b>入口</b><span>未授权文件上传</span></div>
                      <code>UPLOAD-01</code>
                    </li>
                    <li>
                      <span class="lp-chain-dot" aria-hidden="true"></span>
                      <div><b>权限提升</b><span>上传 WebShell</span></div>
                      <code>RCE-02</code>
                    </li>
                    <li>
                      <span class="lp-chain-dot" aria-hidden="true"></span>
                      <div><b>横向</b><span>读取内网配置</span></div>
                      <code>LATERAL-03</code>
                    </li>
                  </ol>
                  <div class="lp-evidence">
                    <el-icon :size="13" aria-hidden="true"><Lock /></el-icon>
                    <span>证据哈希链</span>
                    <code>sha256:9f2c…a71</code>
                  </div>
                  <div class="lp-visual-foot">CHAIN + EVIDENCE, TOGETHER</div>
                </div>
              </div>
            </article>
          </div>
        </div>
      </section>

      <!-- ===================== 安全与合规 ===================== -->
      <section id="security" class="lp-section" aria-labelledby="security-title">
        <div class="lp-container">
          <div class="lp-security">
            <div class="lp-security-intro" data-reveal>
              <span class="lp-eyebrow">SECURITY &amp; COMPLIANCE</span>
              <h2 id="security-title" class="lp-h2">默认安全基线，数据不出域</h2>
              <p class="lp-security-lead">
                按等保 2.0 的控制思路设计：身份鉴别、访问控制、安全审计、入侵防范逐项落地。平台只做授权范围内的测试。
              </p>

              <div class="lp-compliance">
                <div class="lp-compliance-head">
                  <span class="lp-panel-icon" aria-hidden="true">
                    <el-icon :size="15"><Lock /></el-icon>
                  </span>
                  <span>等保 2.0 · 三级控制思路</span>
                </div>
                <ul>
                  <li>身份鉴别</li>
                  <li>访问控制</li>
                  <li>安全审计</li>
                  <li>入侵防范</li>
                </ul>
              </div>
            </div>

            <ul class="lp-check-grid">
              <li
                v-for="(item, index) in securityItems"
                :key="item.title"
                data-reveal
                :style="{ '--d': (index % 2) * 60 + 'ms' }"
              >
                <span class="lp-check-icon" aria-hidden="true">
                  <el-icon :size="12"><Check /></el-icon>
                </span>
                <div>
                  <h3>{{ item.title }}</h3>
                  <p>{{ item.desc }}</p>
                </div>
              </li>
            </ul>
          </div>
        </div>
      </section>

      <!-- ===================== FAQ ===================== -->
      <section
        id="faq"
        class="lp-section lp-section-tinted"
        aria-labelledby="faq-title"
      >
        <div class="lp-container">
          <div class="lp-faq">
            <div class="lp-faq-intro" data-reveal>
              <span class="lp-eyebrow">FAQ</span>
              <h2 id="faq-title" class="lp-h2">部署与使用常见问题</h2>
              <p>
                没有找到答案？联系安全团队获取部署评估、离线包说明与技术资料。
              </p>
              <a
                class="lp-text-link"
                href="mailto:contact@sentinel-x.dev"
                aria-label="发送邮件至 contact@sentinel-x.dev"
              >
                contact@sentinel-x.dev
                <el-icon :size="14" aria-hidden="true"><ArrowRight /></el-icon>
              </a>
            </div>

            <div class="lp-faq-panel" data-reveal>
              <el-collapse v-model="activeFaq" accordion class="lp-faq-list">
                <el-collapse-item
                  v-for="(item, index) in faqs"
                  :key="item.q"
                  :name="'q' + index"
                >
                  <template #title>
                    <span class="lp-faq-num">{{ String(index + 1).padStart(2, '0') }}</span>
                    <span class="lp-faq-q">{{ item.q }}</span>
                  </template>
                  <p class="lp-faq-a">{{ item.a }}</p>
                </el-collapse-item>
              </el-collapse>
            </div>
          </div>
        </div>
      </section>

      <!-- ===================== 底部 CTA ===================== -->
      <section class="lp-cta" aria-labelledby="cta-title">
        <div class="lp-container">
          <div class="lp-cta-card" data-reveal>
            <div class="lp-cta-glow" aria-hidden="true"></div>
            <span class="lp-eyebrow">GET STARTED</span>
            <h2 id="cta-title">把渗透测试，变成可复现的工程流程</h2>
            <p>
              从一次授权扫描开始：资产建模、分支验证、证据报告，全流程在一个平台内完成。
            </p>
            <div class="lp-cta-actions">
              <button
                type="button"
                class="lp-btn lp-btn-primary lp-btn-lg"
                @click="go('/register')"
              >
                免费注册
                <el-icon :size="16" aria-hidden="true"><ArrowRight /></el-icon>
              </button>
              <button
                type="button"
                class="lp-btn lp-btn-ghost lp-btn-lg"
                @click="go('/login')"
              >
                已有账号，登录
              </button>
            </div>
            <div class="lp-cta-meta">
              <span>私有化部署</span>
              <span>BYOK</span>
              <span>证据链</span>
              <span>离线可用</span>
            </div>
          </div>
        </div>
      </section>
    </main>

    <!-- ===================== 授权提示 ===================== -->
    <div class="lp-legal" role="note">
      <span class="lp-legal-dot" aria-hidden="true"></span>
      <el-icon :size="13" aria-hidden="true"><Warning /></el-icon>
      仅限授权测试 · 未授权渗透测试违法
    </div>

    <!-- ===================== Footer ===================== -->
    <footer class="lp-footer">
      <div class="lp-container">
        <div class="lp-footer-grid">
          <div class="lp-footer-brand">
            <a
              class="lp-logo"
              href="#main"
              aria-label="Sentinel-X，返回页面顶部"
              @click.prevent="scrollToId('main')"
            >
              <span class="lp-logo-mark" aria-hidden="true">
                <svg viewBox="0 0 24 24" fill="none">
                  <path
                    d="M12 2.6 4.6 6.2v5.6c0 4.6 3.1 8.6 7.4 9.6 4.3-1 7.4-5 7.4-9.6V6.2L12 2.6Z"
                    stroke="currentColor"
                    stroke-width="1.6"
                    stroke-linejoin="round"
                  />
                  <path
                    d="m8.9 11.9 2.1 2.1 4.1-4.2"
                    stroke="currentColor"
                    stroke-width="1.8"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                </svg>
              </span>
              <span class="lp-logo-text">Sentinel-X</span>
            </a>
            <p>
              AI 驱动的自动化渗透测试平台。确定性优先，证据可复核，支持离线与私有化部署。
            </p>
            <span class="lp-footer-status">
              <i aria-hidden="true"></i>
              私有化 · 可离线
            </span>
          </div>

          <div
            v-for="column in footerColumns"
            :key="column.title"
            class="lp-footer-col"
          >
            <h4>{{ column.title }}</h4>
            <ul>
              <li v-for="link in column.links" :key="link.label">
                <a
                  v-if="link.to"
                  :href="'#' + link.to"
                  :aria-label="link.label + '，页内跳转'"
                  @click.prevent="scrollToId(link.to)"
                >
                  {{ link.label }}
                </a>
                <a
                  v-else-if="link.href"
                  :href="link.href"
                  :aria-label="link.label"
                >
                  {{ link.label }}
                </a>
                <span v-else class="is-muted">{{ link.label }}</span>
              </li>
            </ul>
          </div>
        </div>

        <div class="lp-footer-bottom">
          <span>© 2026 Sentinel-X. All rights reserved.</span>
          <span class="lp-footer-legal">
            <a href="mailto:security@sentinel-x.dev" aria-label="安全响应邮箱">
              security@sentinel-x.dev
            </a>
            <span class="lp-meta-dot" aria-hidden="true"></span>
            浙ICP备00000000号-1（占位）
          </span>
        </div>
      </div>
    </footer>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import {
  Aim,
  ArrowRight,
  Check,
  CircleCheck,
  Close,
  Cpu,
  DataAnalysis,
  Document,
  Key,
  Lock,
  Menu,
  Monitor,
  Operation,
  Promotion,
  SetUp,
  Share,
  Warning
} from '@element-plus/icons-vue'
import '../styles/landing.css'

const router = useRouter()
const go = (path) => router.push(path)

const reducedMotion =
  typeof window !== 'undefined' &&
  window.matchMedia('(prefers-reduced-motion: reduce)').matches

/* ---------- 导航 ---------- */
const navLinks = [
  { id: 'capabilities', label: '能力' },
  { id: 'architecture', label: '架构' },
  { id: 'workflow', label: '流程' },
  { id: 'advantages', label: '优势' },
  { id: 'security', label: '安全' },
  { id: 'faq', label: 'FAQ' }
]

const scrolled = ref(false)
const mobileOpen = ref(false)
const activeSection = ref('')

function onScroll() {
  scrolled.value = window.scrollY > 24
}

function onResize() {
  if (window.innerWidth > 1024 && mobileOpen.value) mobileOpen.value = false
}

function onKeydown(event) {
  if (event.key === 'Escape') mobileOpen.value = false
}

function scrollToId(id) {
  const el = document.getElementById(id)
  if (!el) return
  const top = el.getBoundingClientRect().top + window.scrollY - (id === 'main' ? 0 : 84)
  window.scrollTo({
    top: Math.max(top, 0),
    behavior: reducedMotion ? 'auto' : 'smooth'
  })
}

function handleMobileNav(id, path) {
  mobileOpen.value = false
  if (path) {
    go(path)
    return
  }
  if (id) {
    nextTick(() => scrollToId(id))
  }
}

/* ---------- 信任徽章 ---------- */
const trustBadges = [
  { label: '离线部署', icon: Lock },
  { label: 'BYOK', icon: Key },
  { label: '证据链', icon: Document },
  { label: '确定性优先', icon: Aim }
]

/* ---------- 数据条 ---------- */
const stats = [
  {
    label: '自动化测试',
    note: '覆盖 CP-1 ~ CP-8 的用例集',
    key: 'automation',
    suffix: '+',
    unit: '',
    aria: '920 项以上自动化测试'
  },
  {
    label: 'CVE 离线库',
    note: '本地检索，不依赖外网',
    key: 'cve',
    suffix: '',
    unit: '条',
    aria: '416,408 条 CVE 离线数据'
  },
  {
    label: 'CPE 关系',
    note: '组件、版本与漏洞映射',
    key: 'cpe',
    suffix: '',
    unit: '条',
    aria: '2,717,764 条 CPE 关系'
  },
  {
    label: '协议与容器',
    note: '12 类容器化执行环境',
    static: '8',
    suffix: '',
    unit: '类协议',
    aria: '支持 8 类协议与 12 类容器化执行环境'
  }
]

const counts = reactive({
  automation: reducedMotion ? 920 : 0,
  cve: reducedMotion ? 416408 : 0,
  cpe: reducedMotion ? 2717764 : 0
})

const numberFormatter = new Intl.NumberFormat('en-US')
const formatNumber = (value) => numberFormatter.format(value)

let statsObserver = null
let statsRaf = 0

function runCountUp() {
  const targets = { automation: 920, cve: 416408, cpe: 2717764 }
  const duration = 1400
  const start = performance.now()

  const tick = (now) => {
    const progress = Math.min((now - start) / duration, 1)
    const eased = 1 - Math.pow(1 - progress, 3)
    counts.automation = Math.round(targets.automation * eased)
    counts.cve = Math.round(targets.cve * eased)
    counts.cpe = Math.round(targets.cpe * eased)
    if (progress < 1) {
      statsRaf = requestAnimationFrame(tick)
    }
  }

  statsRaf = requestAnimationFrame(tick)
}

function setupStats() {
  const target = document.querySelector('.lp-stats')
  if (!target) return
  if (reducedMotion || !('IntersectionObserver' in window)) {
    counts.automation = 920
    counts.cve = 416408
    counts.cpe = 2717764
    return
  }

  counts.automation = 0
  counts.cve = 0
  counts.cpe = 0

  statsObserver = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return
        runCountUp()
        statsObserver.disconnect()
      })
    },
    { threshold: 0.35 }
  )
  statsObserver.observe(target)
}

/* ---------- 能力矩阵 ---------- */
const capabilities = [
  {
    code: 'CP-1',
    title: '任务编排',
    en: 'Orchestration',
    icon: Operation,
    desc: '按攻击面动态拆解任务，多 Agent 并行推进；状态机驱动，支持断点续跑与人工接管。',
    tags: ['任务编排', '状态机', '断点续跑']
  },
  {
    code: 'CP-2',
    title: '树突探测',
    en: 'Dendritic Mapping',
    icon: Share,
    desc: '树突式分支探测，从单一入口递归展开资产、接口与隐藏路径，持续补全资产拓扑。',
    tags: ['递归测绘', '分支探索', '资产拓扑']
  },
  {
    code: 'CP-3',
    title: '协议探测',
    en: 'Protocol Probe',
    icon: Promotion,
    desc: '识别 HTTP、WebSocket、gRPC 等协议指纹，并校验解析语义差异，发现协议层缺口。',
    tags: ['8 类协议', '指纹识别', '语义校验']
  },
  {
    code: 'CP-4',
    title: '越权检测',
    en: 'Access Control',
    icon: Key,
    desc: '双账号对照与角色矩阵交叉验证，定位水平越权、垂直越权与缺失的对象级校验。',
    tags: ['水平越权', '垂直越权', '角色矩阵']
  },
  {
    code: 'CP-5',
    title: 'Web 漏洞',
    en: 'Web Exploitation',
    icon: Monitor,
    desc: '覆盖注入、XSS、文件上传等常见漏洞，并完成可利用性验证，而非仅做特征匹配。',
    tags: ['SQLi / XSS', '文件上传', '可利用验证']
  },
  {
    code: 'CP-6',
    title: '业务逻辑',
    en: 'Business Logic',
    icon: SetUp,
    desc: '对业务状态机建模，推演支付、订单与并发链路中的顺序绕过、重放与竞争缺陷。',
    tags: ['状态迁移', '并发竞争', '支付链路']
  },
  {
    code: 'CP-7',
    title: 'CVE 情报',
    en: 'Vulnerability Intel',
    icon: DataAnalysis,
    desc: '基于离线 CVE / CPE 库做版本比对与组件指纹匹配，输出可验证、可追溯的条目。',
    tags: ['416,408 CVE', '2.7M CPE', '版本比对']
  },
  {
    code: 'CP-8',
    title: 'AI 自身安全',
    en: 'AI Security',
    icon: Cpu,
    desc: '面向 LLM 应用的提示注入、越权工具调用与数据外泄测试，覆盖 Agent 供应链风险。',
    tags: ['提示注入', '工具越权', '数据外泄']
  }
]

/* ---------- 架构 ---------- */
const layers = [
  {
    code: 'L1',
    name: '接入层',
    tech: 'Nginx',
    desc: 'TLS 终止、限流与路由分发，统一对外入口并承载静态资源与灰度流量。',
    tags: ['Nginx', 'TLS 1.3', 'Rate Limit']
  },
  {
    code: 'L2',
    name: '应用层',
    tech: 'Spring Boot',
    desc: '认证鉴权、项目管理、任务编排、报告与审计，通过 REST 与 SSE 对外服务。',
    tags: ['Spring Boot 3', 'JWT / RBAC', 'SSE']
  },
  {
    code: 'L3',
    name: 'AI 中台',
    tech: 'FastAPI',
    desc: 'Agent 调度、工具调用与 RAG 检索；统一模型网关，隔离不同模型提供方差异。',
    tags: ['FastAPI', 'Agent / RAG', 'Model Gateway']
  },
  {
    code: 'L4',
    name: '执行引擎',
    tech: 'Python',
    desc: '协议探测、漏洞验证与分支执行，任务在沙箱内运行，资源与网络按需隔离。',
    tags: ['Python 3.11', 'Sandbox', 'Playwright']
  },
  {
    code: 'L5',
    name: '数据层',
    tech: 'MySQL · Redis · MQ · Qdrant',
    desc: '业务数据、缓存、异步队列与向量检索分层存储，按项目隔离并支持备份恢复。',
    tags: ['MySQL 8', 'Redis 7', 'RabbitMQ', 'Qdrant']
  }
]

const flows = [
  { label: 'HTTPS / SSE', desc: '请求与事件流' },
  { label: 'REST / JWT', desc: '认证与任务下发' },
  { label: 'HTTP / gRPC', desc: 'Agent 工具调用' },
  { label: 'SQL / Queue / Vector', desc: '持久化与检索' }
]

/* ---------- 工作流 ---------- */
const steps = [
  {
    no: '01',
    en: 'Asset Modeling',
    title: '资产建模',
    desc: '导入域名、IP、仓库与测试账号，生成资产图与授权范围，明确本次测试的边界。',
    meta: '输入：目标清单 / 授权书'
  },
  {
    no: '02',
    en: 'Automated Scanning',
    title: '智能扫描',
    desc: '编排引擎按资产类型分派 CP-1 ~ CP-7 能力，并行探测并持续收敛候选发现。',
    meta: '产出：候选发现 / 覆盖报告'
  },
  {
    no: '03',
    en: 'Branch Validation',
    title: '分支验证',
    desc: '对候选发现做二次利用与影响面验证；分支成功进入证据采集，失败则记录原因。',
    meta: '产出：可利用性结论'
  },
  {
    no: '04',
    en: 'Evidence & Report',
    title: '证据与报告',
    desc: '固化请求、响应、时间戳与哈希，生成可复核报告，支持导出与验收字段对齐。',
    meta: '产出：报告 / 证据链'
  }
]

/* ---------- 差异化优势 ---------- */
const advantages = [
  {
    eyebrow: 'DETERMINISTIC FIRST',
    title: '确定性优先，LLM 只做兜底',
    desc: '规则引擎与指纹库先判定，命中即进入验证；LLM 仅处理歧义路径与未知语义。结论来自可复现的执行，而不是模型的自由发挥。',
    points: [
      '规则命中直接验证，输出可复现',
      'LLM 结论必须附带执行证据',
      '同一输入，同一结论'
    ],
    visual: 'decision'
  },
  {
    eyebrow: 'BYOK COST CONTROL',
    title: 'BYOK：模型成本可控、可审计',
    desc: '平台不转售模型额度。使用你自己的 API Key 或本地推理端点，按项目设置预算上限与并发配额，成本发生在你的账户里。',
    points: [
      '不收取模型差价',
      '按任务或项目设置预算上限',
      '支持 DeepSeek、OpenAI 兼容与本地 vLLM'
    ],
    visual: 'cost'
  },
  {
    eyebrow: 'PRIVATE & OFFLINE',
    title: '离线部署，数据不出域',
    desc: '支持单机 Compose、私有云 K8s 与纯离线交付。CVE / CPE 库、向量库、模型端点全部落在你的网络边界内。',
    points: [
      '默认零公网出站',
      '可对接本地 Ollama / vLLM',
      '离线升级包导入，支持灰度'
    ],
    visual: 'offline'
  },
  {
    eyebrow: 'CHAIN & EVIDENCE',
    title: '攻击链与证据链，一起交付',
    desc: '每条发现都挂载完整攻击链与证据材料：请求、响应、时间戳与哈希。报告可复核、可复现，而不是一张截图。',
    points: [
      '攻击链自动串联入口与影响',
      '证据哈希链防篡改',
      '报告字段对齐验收要求'
    ],
    visual: 'chain'
  }
]

const costBars = [28, 44, 36, 58, 48, 66, 54, 72]

/* ---------- 安全与合规 ---------- */
const securityItems = [
  {
    title: '等保 2.0 思路',
    desc: '控制项映射到身份鉴别、访问控制、安全审计与入侵防范，交付材料可直接引用。'
  },
  {
    title: '数据不出域',
    desc: '默认本地推理与本地向量库，扫描数据、模型输入输出不离开部署边界。'
  },
  {
    title: '全量审计日志',
    desc: '登录、授权、扫描动作、模型调用与报告导出全部留痕，支持导出与留存策略。'
  },
  {
    title: '最小权限',
    desc: 'RBAC 角色矩阵与项目级数据隔离；临时凭证按任务签发，用完即回收。'
  },
  {
    title: '授权边界',
    desc: '扫描前登记授权书、目标白名单与时间窗口，越界目标默认拒绝执行。'
  },
  {
    title: '密钥管理',
    desc: 'BYOK 密钥加密存储，仅在实际调用时解密；支持按项目隔离与定期轮换。'
  },
  {
    title: '证据完整性',
    desc: '发现与证据哈希绑定，报告生成后不可静默修改，关键操作可复核。'
  },
  {
    title: '合规输出',
    desc: '报告字段对齐甲方验收与监管检查，支持脱敏与分级披露。'
  }
]

/* ---------- FAQ ---------- */
const activeFaq = ref('q0')

const faqs = [
  {
    q: '支持哪些部署方式？',
    a: '支持 Docker Compose 单机部署、私有云 Kubernetes 与纯离线交付包三种形态。离线包内含应用镜像、CVE / CPE 库、向量库与升级工具，不依赖公网 Registry 或外部 API；升级可先在测试环境灰度，再导入生产。'
  },
  {
    q: '必须使用云端大模型吗？',
    a: '不必须。平台通过 BYOK 接入 DeepSeek、OpenAI 兼容端点，也可对接本地 vLLM、Ollama 等推理服务。模型只负责歧义路径与语义判断，确定性规则与验证流程不依赖模型在线。'
  },
  {
    q: '扫描靶机需要什么授权？',
    a: '仅可测试你拥有或已获得书面授权的目标。创建任务时需登记授权范围、目标白名单与测试时间窗口，超出范围的目标默认拒绝执行。未授权渗透测试违法。'
  },
  {
    q: '如何降低误报？',
    a: '每条候选发现都要经过二次验证：复现请求、校验响应差异、确认影响面，并附上请求 / 响应、时间戳与哈希。LLM 结论没有执行证据时不会进入报告；复核人可回放验证过程。'
  },
  {
    q: '大规模资产的性能如何？',
    a: '编排层按资产与能力拆分任务，通过队列削峰并限制单目标并发；引擎支持断点续跑与失败重试。CVE / CPE 查询走本地索引，常用检索在毫秒级返回。单任务通常耗时 12–40 分钟，取决于资产规模与验证深度。'
  },
  {
    q: 'License 如何计费？',
    a: '私有化 License 按部署实例与年度授权，包含平台能力与离线库更新；BYOK 的模型费用由你直接支付给模型提供方，平台不赚取差价。提供试用 License 与 PoC 支持，具体范围以合同为准。'
  }
]

/* ---------- Footer ---------- */
const footerColumns = [
  {
    title: '产品',
    links: [
      { label: '能力矩阵', to: 'capabilities' },
      { label: '系统架构', to: 'architecture' },
      { label: '工作流', to: 'workflow' },
      { label: '安全与合规', to: 'security' }
    ]
  },
  {
    title: '资源',
    links: [
      { label: '快速开始', to: 'faq' },
      { label: '部署指南', to: 'faq' },
      { label: '常见问题', to: 'faq' },
      { label: 'API 文档' }
    ]
  },
  {
    title: '公司',
    links: [
      { label: '关于我们' },
      { label: '安全响应', href: 'mailto:security@sentinel-x.dev' },
      { label: '加入我们' },
      { label: '合作伙伴' }
    ]
  },
  {
    title: '联系',
    links: [
      { label: 'contact@sentinel-x.dev', href: 'mailto:contact@sentinel-x.dev' },
      { label: '中国 · 杭州' },
      { label: '工作日 09:30–18:30' },
      { label: '预约部署评估', href: 'mailto:contact@sentinel-x.dev?subject=部署评估' }
    ]
  }
]

/* ---------- 进入视口淡入 ---------- */
let revealObserver = null
let sectionObserver = null

function setupReveal() {
  const elements = document.querySelectorAll('.landing [data-reveal]')
  if (!elements.length) return

  if (reducedMotion || !('IntersectionObserver' in window)) {
    elements.forEach((el) => el.classList.add('is-in'))
    return
  }

  const root = document.querySelector('.landing')
  if (root) root.classList.add('is-anim')

  revealObserver = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return
        entry.target.classList.add('is-in')
        revealObserver.unobserve(entry.target)
      })
    },
    { threshold: 0.12, rootMargin: '0px 0px -6% 0px' }
  )
  elements.forEach((el) => revealObserver.observe(el))
}

function setupSectionSpy() {
  if (!('IntersectionObserver' in window)) return
  sectionObserver = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) activeSection.value = entry.target.id
      })
    },
    { rootMargin: '-45% 0px -50% 0px', threshold: 0 }
  )
  navLinks.forEach((item) => {
    const el = document.getElementById(item.id)
    if (el) sectionObserver.observe(el)
  })
}

onMounted(() => {
  onScroll()
  window.addEventListener('scroll', onScroll, { passive: true })
  window.addEventListener('resize', onResize, { passive: true })
  window.addEventListener('keydown', onKeydown)

  nextTick(() => {
    setupReveal()
    setupStats()
    setupSectionSpy()
  })
})

onBeforeUnmount(() => {
  window.removeEventListener('scroll', onScroll)
  window.removeEventListener('resize', onResize)
  window.removeEventListener('keydown', onKeydown)
  if (revealObserver) revealObserver.disconnect()
  if (statsObserver) statsObserver.disconnect()
  if (sectionObserver) sectionObserver.disconnect()
  if (statsRaf) cancelAnimationFrame(statsRaf)
})
</script>
