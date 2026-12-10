<template>
  <div class="welcome">
    <header class="welcome-nav">
      <router-link class="welcome-brand" to="/welcome">
        <span class="welcome-brand__mark">A</span>
        <span>AIAS</span>
      </router-link>
      <nav class="welcome-links" aria-label="首页导航">
        <a href="#workspace">工作台</a>
        <a href="#tasks">任务</a>
        <a href="#evidence">证据</a>
        <a href="#capabilities">能力</a>
        <a href="#deploy">部署</a>
      </nav>
      <div class="welcome-actions">
        <router-link class="welcome-login" to="/login">登录</router-link>
        <router-link class="welcome-cta" to="/login">打开工作台</router-link>
      </div>
    </header>

    <main>
      <section class="welcome-hero">
        <p class="welcome-kicker">AIAS 8.0</p>
        <h1>把安全工作整理成<br />可以复现的任务。</h1>
        <p class="welcome-lead">
          从授权目标开始，记录每一次判断、动作和证据。任务结束后，得到一份可以阅读、可以复现的报告。
        </p>
        <div class="welcome-hero__actions">
          <router-link class="welcome-cta welcome-cta--large" to="/login">打开工作台</router-link>
          <a class="welcome-secondary" href="#workspace">了解工作方式</a>
        </div>
        <p class="welcome-note">本地部署 · BYOK · 证据优先</p>
      </section>

      <section id="workspace" class="welcome-section">
        <p class="welcome-kicker">工作台</p>
        <h2>先处理需要你介入的事。</h2>
        <p class="welcome-section__lead">概览不是指标墙。它只回答三个问题：什么在运行、什么在等你、最近完成了什么。</p>
        <div class="welcome-grid">
          <article class="welcome-card">
            <span class="welcome-card__index">01</span>
            <h3>任务优先</h3>
            <p>任务有明确状态：运行、等待验证码、等待凭据、等待审批、生成报告。</p>
          </article>
          <article class="welcome-card">
            <span class="welcome-card__index">02</span>
            <h3>推理可见</h3>
            <p>每个判断、动作和观察按时间记录，不把思考过程伪装成最终结论。</p>
          </article>
          <article class="welcome-card">
            <span class="welcome-card__index">03</span>
            <h3>证据闭环</h3>
            <p>确认后的请求、响应、截图和 PoC 进入证据链，报告从证据生成。</p>
          </article>
        </div>
      </section>

      <section id="tasks" class="welcome-section welcome-section--quiet">
        <p class="welcome-kicker">任务</p>
        <h2>一条任务，一条时间线。</h2>
        <p class="welcome-section__lead">从目标、假设、尝试到结论，所有东西都留在同一个地方。</p>
        <div class="task-preview">
          <div class="task-preview__head">
            <span class="status status--waiting"><i class="status__dot"></i>等待验证码</span>
            <span class="mono">example.com</span>
          </div>
          <div class="task-preview__row">
            <span>观察</span>
            <p>目标返回了登录挑战，需要人工完成一次验证。</p>
            <span class="small">14:21</span>
          </div>
          <div class="task-preview__row">
            <span>下一步</span>
            <p>提交验证码后继续验证 IDOR 假设。</p>
            <span class="small">等待</span>
          </div>
        </div>
      </section>

      <section id="evidence" class="welcome-section">
        <p class="welcome-kicker">证据</p>
        <h2>报告不是总结，是证据的排版。</h2>
        <p class="welcome-section__lead">每一条发现都能回到请求、响应和复现步骤。</p>
        <div class="welcome-grid">
          <article class="welcome-card">
            <h3>可读</h3>
            <p>像文档一样阅读，支持打印和 PDF。</p>
          </article>
          <article class="welcome-card">
            <h3>可查</h3>
            <p>证据带 hash，修改会留下痕迹。</p>
          </article>
          <article class="welcome-card">
            <h3>可复现</h3>
            <p>PoC 和步骤独立于报告正文保存。</p>
          </article>
        </div>
      </section>

      <section id="flow" class="welcome-section welcome-section--quiet">
        <p class="welcome-kicker">流程</p>
        <h2>四步，从授权到报告。</h2>
        <p class="welcome-section__lead">每一步都有明确产出：你能看到任务停在哪一步、为什么停。</p>
        <ol class="welcome-flow">
          <li class="welcome-card">
            <span class="welcome-card__index">01 授权</span>
            <h3>先写清授权范围</h3>
            <p>你看到：目标地址、允许的主机、只读开关，以及"只对授权目标动作"的确认项。</p>
          </li>
          <li class="welcome-card">
            <span class="welcome-card__index">02 建任务</span>
            <h3>登记一条任务</h3>
            <p>你看到：任务进入队列，状态从已创建变成运行中，自动/引导/深度模式写在任务详情里。</p>
          </li>
          <li class="welcome-card">
            <span class="welcome-card__index">03 推理与证据</span>
            <h3>看它怎么想、怎么试</h3>
            <p>你看到：按时间排列的推理、动作和观察，以及每条发现对应的请求、响应与截图。</p>
          </li>
          <li class="welcome-card">
            <span class="welcome-card__index">04 出报告</span>
            <h3>拿一份可复现的报告</h3>
            <p>你看到：任务结束后自动生成的报告，可预览、下载 markdown 或导出 PDF。</p>
          </li>
        </ol>
      </section>

      <section id="capabilities" class="welcome-section">
        <p class="welcome-kicker">能力</p>
        <h2>八类能力，每类都带一句边界。</h2>
        <p class="welcome-section__lead">能力名与引擎里的检测插件对齐；边界写在这里，是为了让你知道什么情况下结论会降级。</p>
        <div class="welcome-grid">
          <article class="welcome-card">
            <h3>SQL 注入</h3>
            <p>只在授权目标上做检测与验证；命中要有可复现的请求与响应，不靠报错关键字猜结论。</p>
          </article>
          <article class="welcome-card">
            <h3>XSS</h3>
            <p>区分反射点与存储点；只验证到可证明执行的位置，不往目标留长期 payload。</p>
          </article>
          <article class="welcome-card">
            <h3>SSRF</h3>
            <p>优先用带 token 的回连确认；内网地址只作为证据记录，不做真实隧道。</p>
          </article>
          <article class="welcome-card">
            <h3>越权 / IDOR</h3>
            <p>IDOR 需身份基线（两个账号的会话）；缺基线时判 inconclusive，不写成"确认越权"。</p>
          </article>
          <article class="welcome-card">
            <h3>业务逻辑</h3>
            <p>按范围说明里的边界验证（例如只测 /api，不碰支付）；范围之外的一律不动。</p>
          </article>
          <article class="welcome-card">
            <h3>源码审计</h3>
            <p>静态扫描给出可疑点与依据；没有运行时证据的条目只作线索，不进"已确认发现"。</p>
          </article>
          <article class="welcome-card">
            <h3>占位符链</h3>
            <p>跨步引用只保留摘要（url / status / keys）；解析不到时显式报错，不拿错值往下走。</p>
          </article>
          <article class="welcome-card">
            <h3>flag 探测</h3>
            <p>用于靶场或比赛环境确认目标达成；它只是证据条目，不替代漏洞本身的判定。</p>
          </article>
        </div>
      </section>

      <section id="boundaries" class="welcome-section welcome-section--quiet">
        <p class="welcome-kicker">边界与授权</p>
        <h2>能做什么写在能力里，不能做什么写在这里。</h2>
        <p class="welcome-section__lead">这不是免责声明，是运行时限制：下面每一条都在系统里生效。</p>
        <ul class="welcome-list">
          <li>
            <strong>只对授权目标动作。</strong>
            <span>登记任务时必须写目标与范围说明；范围外的接口不测、不改、不压测。</span>
          </li>
          <li>
            <strong>不做真实内网隧道。</strong>
            <span>没有 SOCKS、端口转发和 pivot 通道；定位是渗透测试与漏洞验证，不是内网渗透平台。</span>
          </li>
          <li>
            <strong>报告未完成时明确标注 incomplete。</strong>
            <span>停止的任务出的是「（未完成）」报告，不会被当成完整结论使用。</span>
          </li>
          <li>
            <strong>不确定就写不确定。</strong>
            <span>缺身份基线、缺回连证据的判断记为 inconclusive，不猜成"确认"。</span>
          </li>
        </ul>
      </section>

      <section id="deploy" class="welcome-section">
        <p class="welcome-kicker">部署与访问</p>
        <h2>一台内网机器，浏览器直接用。</h2>
        <p class="welcome-section__lead">没有 SaaS 版本，也没有把数据送出内网的路径。</p>
        <div class="welcome-grid">
          <article class="welcome-card">
            <h3>一台内网机器</h3>
            <p>后端、AI 中台、引擎、数据库跑在同一台机器的容器里，一条部署命令起全套。</p>
          </article>
          <article class="welcome-card">
            <h3>同内网浏览器访问</h3>
            <p>同一内网的其它机器用浏览器登录即可，不需要装客户端或插件。</p>
          </article>
          <article class="welcome-card">
            <h3>不对公网开放</h3>
            <p>部署形态是单机内网、单租户；不做公网暴露，也不做多租户隔离。</p>
          </article>
          <article class="welcome-card">
            <h3>BYOK：模型 key 本地配置</h3>
            <p>模型 key 在本地配置里填、不外发；没有可用 key 时任务停在等待输入，等你补齐。</p>
          </article>
        </div>
      </section>
    </main>

    <footer class="welcome-footer">
      <span>AIAS · 安全运营工作台</span>
      <span data-test="welcome-version">版本 v{{ appVersion }} · 构建 {{ buildDate }}</span>
    </footer>
  </div>
</template>

<script setup>
import pkg from '../../package.json'

// 版本号只从 package.json 读，不在页面里手写；构建日期由 vite define 注入，
// 本地（未注入 define 时）回落到当天日期，仅用于页脚展示，不参与任何判断。
const appVersion = pkg?.version || 'dev'
const injectedBuildDate = typeof __AIAS_BUILD_DATE__ === 'string' ? __AIAS_BUILD_DATE__ : ''
const buildDate = injectedBuildDate || localDate()

function localDate() {
  const now = new Date()
  const month = String(now.getMonth() + 1).padStart(2, '0')
  const day = String(now.getDate()).padStart(2, '0')
  return `${now.getFullYear()}-${month}-${day}`
}
</script>

<style scoped>
.welcome {
  min-height: 100vh;
  background: var(--bg);
  color: var(--text);
}
.welcome-nav {
  position: sticky;
  top: 0;
  z-index: 10;
  display: flex;
  align-items: center;
  gap: 32px;
  height: 56px;
  padding: 0 max(24px, calc((100vw - 1120px) / 2));
  background: color-mix(in srgb, var(--bg) 86%, transparent);
  border-bottom: 1px solid var(--line);
  backdrop-filter: saturate(180%) blur(18px);
}
.welcome-brand {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text);
  font-weight: 650;
  letter-spacing: -0.02em;
}
.welcome-brand__mark {
  width: 26px;
  height: 26px;
  display: grid;
  place-items: center;
  border-radius: 8px;
  background: var(--blue);
  color: #fff;
  font-size: 11px;
  font-weight: 700;
}
.welcome-links {
  display: flex;
  gap: 22px;
  color: var(--text-2);
  font-size: 12.5px;
}
.welcome-links a:hover {
  color: var(--text);
}
.welcome-actions {
  display: flex;
  align-items: center;
  gap: 16px;
  margin-left: auto;
}
.welcome-login {
  color: var(--text);
  font-size: 12.5px;
}
.welcome-cta {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 34px;
  padding: 0 14px;
  border-radius: 8px;
  background: var(--blue);
  color: #fff;
  font-size: 12.5px;
  font-weight: 550;
}
.welcome-cta:hover {
  background: var(--blue-hover);
  color: #fff;
}
.welcome-cta--large {
  min-height: 44px;
  padding: 0 20px;
  font-size: 13.5px;
}
.welcome-hero {
  max-width: 1120px;
  margin: 0 auto;
  padding: 112px 24px 96px;
}
.welcome-kicker {
  margin: 0 0 14px;
  color: var(--text-3);
  font-size: 12px;
  font-weight: 500;
  letter-spacing: 0.01em;
}
.welcome-hero h1 {
  max-width: 760px;
  margin: 0;
  font-size: clamp(42px, 6vw, 76px);
  line-height: 1.04;
  font-weight: 700;
  letter-spacing: -0.055em;
}
.welcome-lead {
  max-width: 600px;
  margin: 24px 0 0;
  color: var(--text-2);
  font-size: 17px;
  line-height: 1.65;
}
.welcome-hero__actions {
  display: flex;
  align-items: center;
  gap: 18px;
  margin-top: 32px;
}
.welcome-secondary {
  color: var(--text-2);
  font-size: 13px;
}
.welcome-secondary:hover {
  color: var(--text);
}
.welcome-note {
  margin-top: 18px;
  color: var(--text-3);
  font-size: 11.5px;
}
.welcome-section {
  max-width: 1120px;
  margin: 0 auto;
  padding: 72px 24px;
  border-top: 1px solid var(--line);
}
.welcome-section--quiet {
  border-top: 0;
  padding-top: 0;
}
.welcome-section h2 {
  max-width: 680px;
  margin: 0;
  font-size: clamp(28px, 3.4vw, 42px);
  line-height: 1.12;
  font-weight: 700;
  letter-spacing: -0.045em;
}
.welcome-section__lead {
  max-width: 600px;
  margin: 14px 0 32px;
  color: var(--text-2);
  font-size: 14.5px;
  line-height: 1.7;
}
.welcome-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
}
.welcome-card {
  min-height: 180px;
  padding: 22px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface);
}
.welcome-card__index {
  display: block;
  margin-bottom: 28px;
  color: var(--text-3);
  font-family: var(--mono);
  font-size: 10px;
}
.welcome-card h3 {
  margin: 0 0 8px;
  font-size: 15px;
  font-weight: 600;
}
.welcome-card p {
  margin: 0;
  color: var(--text-2);
  font-size: 12.5px;
  line-height: 1.65;
}
.task-preview {
  max-width: 760px;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface);
}
.task-preview__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 18px;
  border-bottom: 1px solid var(--line);
}
.task-preview__row {
  display: grid;
  grid-template-columns: 70px minmax(0, 1fr) 60px;
  gap: 14px;
  padding: 14px 18px;
  border-bottom: 1px solid var(--line);
  color: var(--text-2);
  font-size: 12.5px;
}
.task-preview__row:last-child {
  border-bottom: 0;
}
.task-preview__row p {
  margin: 0;
  color: var(--text);
}
.welcome-flow {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.welcome-flow .welcome-card {
  min-height: 0;
}
.welcome-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.welcome-list li {
  padding: 18px 20px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface);
}
.welcome-list strong {
  display: block;
  margin-bottom: 6px;
  font-size: 14px;
  font-weight: 600;
}
.welcome-list span {
  color: var(--text-2);
  font-size: 12.5px;
  line-height: 1.65;
}
.welcome-footer {
  display: flex;
  justify-content: space-between;
  max-width: 1120px;
  margin: 0 auto;
  padding: 26px 24px 40px;
  border-top: 1px solid var(--line);
  color: var(--text-3);
  font-size: 11px;
}
@media (max-width: 1080px) {
  .welcome-flow {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .welcome-list {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 800px) {
  .welcome-nav {
    gap: 16px;
    padding: 0 16px;
  }
  .welcome-links {
    display: none;
  }
  .welcome-hero {
    padding: 72px 20px 64px;
  }
  .welcome-section {
    padding: 52px 20px;
  }
  .welcome-grid {
    grid-template-columns: 1fr;
  }
  .welcome-flow {
    grid-template-columns: 1fr;
  }
  .welcome-card {
    min-height: 0;
  }
}
</style>
