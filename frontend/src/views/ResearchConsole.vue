<template>
  <div class="rc">
    <section class="rc-hero">
      <div class="rc-hero__glow rc-hero__glow--a" />
      <div class="rc-hero__glow rc-hero__glow--b" />
      <div class="rc-hero__content">
        <p class="rc-kicker">ZERO-DAY RESEARCH · EVIDENCE FIRST</p>
        <h1>漏洞研究台</h1>
        <p class="rc-sub">
          攻击面 → 污点分析 → 补丁差分 → 定向变异 → 差分验证 → 攻击链。
          规则确定性执行，每个结论都带证据；LLM 只润色，不判定。
        </p>
        <div class="rc-flow">
          <span v-for="(s, i) in stages" :key="s" class="rc-flow__item">
            <span class="rc-flow__idx">{{ i + 1 }}</span>{{ s }}
          </span>
        </div>
      </div>
      <div class="rc-hero__badge">
        <span class="rc-hero__badge-num">{{ findingCount }}</span>
        <span class="rc-hero__badge-label">已确认发现</span>
      </div>
    </section>

    <section class="rc-intent">
      <div class="rc-intent__bar">
        <el-input
          v-model="intentText"
          size="large"
          clearable
          placeholder="用一句话描述任务：CTF Web 题，flag 在 /flag，给了源码… / 测一下这个登录接口有没有越权"
          @keyup.enter="runIntent"
        >
          <template #prepend><el-icon><MagicStick /></el-icon></template>
        </el-input>
        <el-button type="primary" size="large" :loading="intentLoading" @click="runIntent">
          理解意图
        </el-button>
      </div>
      <div v-if="intentResult" class="rc-intent__result">
        <div class="rc-intent__headline">{{ intentResult.summary?.headline }}</div>
        <div class="rc-intent__detail">{{ intentResult.summary?.detail }}</div>
        <div class="rc-chips">
          <el-tag effect="plain" type="info">{{ taskLabel(intentResult.task_type) }}</el-tag>
          <el-tag effect="plain" type="info">{{ targetLabel(intentResult.target_type) }}</el-tag>
          <el-tag v-if="intentResult.ctf" effect="plain" type="warning">
            CTF · {{ intentResult.ctf.category }}（{{ intentResult.ctf.confidence }}%）
          </el-tag>
          <el-tag v-for="f in intentResult.focus || []" :key="f" size="small" effect="plain">{{ f }}</el-tag>
        </div>
        <el-collapse v-if="intentResult.plan?.phases?.length" class="rc-collapse">
          <el-collapse-item v-for="ph in intentResult.plan.phases" :key="ph.name" :title="`${ph.name} · ${ph.goal}`">
            <div v-for="(st, i) in ph.steps" :key="i" class="rc-step">
              <span class="rc-step__dot" />
              <div>
                <div class="rc-step__action">{{ st.action }}</div>
                <div class="rc-step__meta">why: {{ st.why }} · tool: {{ st.tool }} · success: {{ st.success }}</div>
              </div>
            </div>
          </el-collapse-item>
        </el-collapse>
      </div>
    </section>

    <el-tabs v-model="tab" class="rc-tabs">
      <!-- ================= 攻击面 ================= -->
      <el-tab-pane label="攻击面" name="surface">
        <div class="rc-grid">
          <el-card shadow="never" class="rc-card">
            <template #header><div class="rc-card__head"><span>输入</span><span class="rc-hint">URL / HTML / JS / OpenAPI，任填其一</span></div></template>
            <el-form label-position="top" size="default">
              <el-form-item label="目标 URL">
                <el-input v-model="surfaceForm.url" placeholder="https://target.example.com" clearable />
              </el-form-item>
              <el-form-item label="JS 代码 / bundle 片段">
                <el-input v-model="surfaceForm.js" type="textarea" :rows="4" placeholder="fetch('/api/user/1?id=1')" />
              </el-form-item>
              <el-form-item label="HTML">
                <el-input v-model="surfaceForm.html" type="textarea" :rows="3" placeholder="<form action='/login' method='post'>..." />
              </el-form-item>
              <el-form-item label="OpenAPI / Swagger JSON">
                <el-input v-model="surfaceForm.openapi" type="textarea" :rows="3" placeholder='{"paths": {"/api/item": {"get": {}}}}' />
              </el-form-item>
              <el-button type="primary" :loading="surfaceLoading" @click="runSurface">解析攻击面</el-button>
            </el-form>
          </el-card>

          <el-card shadow="never" class="rc-card rc-card--result" v-loading="surfaceLoading">
            <template #header><div class="rc-card__head"><span>结果</span><span class="rc-hint">按研究价值排序</span></div></template>
            <div v-if="!surfaceResult" class="rc-empty">还没有解析结果。填入任意一种输入后点击「解析攻击面」。</div>
            <template v-else>
              <div class="rc-stats">
                <div class="rc-stat"><b>{{ surfaceResult.stats?.endpoints }}</b><span>端点</span></div>
                <div class="rc-stat"><b>{{ surfaceResult.stats?.high_value }}</b><span>高价值</span></div>
                <div class="rc-stat"><b>{{ surfaceResult.stats?.params }}</b><span>参数</span></div>
              </div>
              <div class="rc-ep-list">
                <div v-for="ep in surfaceResult.endpoints" :key="ep.id" class="rc-ep">
                  <div class="rc-ep__head">
                    <span class="rc-method" :class="'is-' + ep.method.toLowerCase()">{{ ep.method }}</span>
                    <code class="rc-ep__path">{{ ep.path }}</code>
                    <span class="rc-ep__score">{{ ep.score }}</span>
                  </div>
                  <div class="rc-ep__params">
                    <el-tag v-for="p in ep.params" :key="p.name + p.location" size="small" effect="plain"
                            :type="p.risk >= 80 ? 'danger' : p.risk >= 60 ? 'warning' : 'info'">
                      {{ p.name }} · {{ p.semantic }}
                    </el-tag>
                    <span v-if="!ep.params.length" class="rc-hint">无参数</span>
                  </div>
                </div>
              </div>
            </template>
          </el-card>
        </div>
      </el-tab-pane>

      <!-- ================= 污点 ================= -->
      <el-tab-pane label="静态污点" name="taint">
        <div class="rc-grid">
          <el-card shadow="never" class="rc-card">
            <template #header><div class="rc-card__head"><span>源码</span><span class="rc-hint">JS/TS 或 Python，自动识别</span></div></template>
            <el-form label-position="top">
              <el-form-item label="语言">
                <el-radio-group v-model="taintForm.language" size="small">
                  <el-radio-button value="auto">自动</el-radio-button>
                  <el-radio-button value="javascript">JS/TS</el-radio-button>
                  <el-radio-button value="python">Python</el-radio-button>
                </el-radio-group>
              </el-form-item>
              <el-form-item label="文件名（可选）">
                <el-input v-model="taintForm.filename" placeholder="server.js" />
              </el-form-item>
              <el-form-item label="代码">
                <el-input v-model="taintForm.code" type="textarea" :rows="12"
                          placeholder="const id = req.query.id; db.query('SELECT * FROM u WHERE id=' + id)" />
              </el-form-item>
              <el-button type="primary" :loading="taintLoading" @click="runTaint">分析 source → sink</el-button>
            </el-form>
          </el-card>

          <el-card shadow="never" class="rc-card rc-card--result" v-loading="taintLoading">
            <template #header><div class="rc-card__head"><span>数据流</span><span class="rc-hint">sanitized 的流不会被静默丢弃</span></div></template>
            <div v-if="!taintResult" class="rc-empty">分析结果会显示 sink、CWE、赋值链与消毒判断。</div>
            <template v-else>
              <div class="rc-stats">
                <div class="rc-stat"><b>{{ taintResult.summary?.flows }}</b><span>污点流</span></div>
                <div class="rc-stat"><b>{{ taintResult.summary?.unsanitized }}</b><span>未消毒</span></div>
                <div class="rc-stat"><b>{{ taintResult.language }}</b><span>语言</span></div>
              </div>
              <div v-if="taintResult.error" class="rc-error">{{ taintResult.error }}</div>
              <div v-for="(f, i) in taintResult.flows" :key="i" class="rc-flow-row">
                <div class="rc-flow-row__top">
                  <span class="rc-sev" :class="'is-' + f.severity">{{ f.severity }}</span>
                  <code>{{ f.sink }}</code>
                  <el-tag size="small" effect="plain">{{ f.cwe }}</el-tag>
                  <el-tag v-if="f.sanitized" size="small" type="warning" effect="plain">sanitized</el-tag>
                  <span class="rc-line">L{{ f.line }}</span>
                </div>
                <pre class="rc-code">{{ f.code }}</pre>
                <div class="rc-flow-row__meta">
                  sources: {{ (f.sources || []).join(', ') || '—' }}
                  <span v-if="f.trace?.length"> · trace: {{ f.trace.join(' → ') }}</span>
                </div>
              </div>
              <div v-if="!taintResult.flows?.length" class="rc-empty">未发现可达的危险汇点（或已被参数化/消毒）。</div>
            </template>
          </el-card>
        </div>
      </el-tab-pane>

      <!-- ================= 补丁差分 ================= -->
      <el-tab-pane label="补丁差分" name="patch">
        <div class="rc-grid">
          <el-card shadow="never" class="rc-card">
            <template #header><div class="rc-card__head"><span>Unified diff</span><span class="rc-hint">没有 CVE 也能从补丁反推旧版本漏洞</span></div></template>
            <el-form label-position="top">
              <el-form-item label="提交信息（可选，用于提取 CVE 编号）">
                <el-input v-model="diffForm.message" placeholder="fix: add authorization check" />
              </el-form-item>
              <el-form-item label="diff">
                <el-input v-model="diffForm.diff" type="textarea" :rows="14"
                          placeholder="--- a/app.py&#10;+++ b/app.py&#10;@@ -1,3 +1,4 @@&#10;-    db.execute('...' + uid)&#10;+    uid = int(uid)" />
              </el-form-item>
              <el-button type="primary" :loading="diffLoading" @click="runDiff">挖掘漏洞假设</el-button>
            </el-form>
          </el-card>

          <el-card shadow="never" class="rc-card rc-card--result" v-loading="diffLoading">
            <template #header><div class="rc-card__head"><span>候选</span><span class="rc-hint">fixed_vuln 表示旧版本很可能可利用</span></div></template>
            <div v-if="!diffResult" class="rc-empty">粘贴一个安全补丁 diff，系统会定位“删除的危险模式 + 新增的防护”。</div>
            <template v-else>
              <div class="rc-stats">
                <div class="rc-stat"><b>{{ diffResult.summary?.candidates }}</b><span>候选</span></div>
                <div class="rc-stat"><b>{{ diffResult.summary?.fixed_vuln }}</b><span>修复型</span></div>
                <div class="rc-stat"><b>{{ diffResult.summary?.files }}</b><span>文件</span></div>
              </div>
              <div v-for="(c, i) in diffResult.candidates" :key="i" class="rc-cand">
                <div class="rc-cand__head">
                  <span class="rc-sev" :class="'is-' + c.severity">{{ c.severity }}</span>
                  <el-tag size="small" effect="plain">{{ c.kind }}</el-tag>
                  <el-tag size="small" type="info" effect="plain">{{ c.cwe }}</el-tag>
                  <span class="rc-cand__conf">置信度 {{ c.confidence }}</span>
                </div>
                <div class="rc-cand__file">{{ c.file }}</div>
                <p class="rc-cand__why">{{ c.rationale }}</p>
                <pre class="rc-code rc-code--old">{{ (c.old_code || []).join('\n') }}</pre>
                <div class="rc-cand__probe">下一步：{{ c.probe }}</div>
              </div>
            </template>
          </el-card>
        </div>
      </el-tab-pane>

      <!-- ================= 实战验证 ================= -->
      <el-tab-pane label="实战验证" name="campaign">
        <el-card shadow="never" class="rc-card rc-campaign">
          <template #header>
            <div class="rc-card__head">
              <span>受控差分验证</span>
              <span class="rc-hint">需要 allowlist + 明确授权；默认只发非破坏性请求</span>
            </div>
          </template>
          <div class="rc-campaign__grid">
            <el-form label-position="top" class="rc-campaign__form">
              <el-form-item label="目标">
                <el-input v-model="campaignForm.target" placeholder="http://127.0.0.1:8000" />
              </el-form-item>
              <el-form-item label="允许主机（逗号分隔）">
                <el-input v-model="campaignForm.allowlist" placeholder="127.0.0.1" />
              </el-form-item>
              <el-form-item label="JS / 端点线索（用于生成攻击面）">
                <el-input v-model="campaignForm.js" type="textarea" :rows="4" placeholder="fetch('/api/item?id=1')" />
              </el-form-item>
              <div class="rc-campaign__row">
                <el-form-item label="探针预算">
                  <el-input-number v-model="campaignForm.budget" :min="10" :max="300" />
                </el-form-item>
                <el-form-item label="请求上限">
                  <el-input-number v-model="campaignForm.maxRequests" :min="10" :max="500" />
                </el-form-item>
              </div>
              <div class="rc-switches">
                <el-checkbox v-model="campaignForm.allowPrivate">允许内网/回环</el-checkbox>
                <el-checkbox v-model="campaignForm.authorizationConfirmed">我确认已获得授权</el-checkbox>
              </div>
              <div class="rc-campaign__actions">
                <el-button :loading="planLoading" @click="runPlan">仅生成计划</el-button>
                <el-button type="primary" :loading="campaignLoading" :disabled="!campaignForm.authorizationConfirmed" @click="runCampaign">
                  开始验证
                </el-button>
              </div>
            </el-form>

            <div class="rc-campaign__result">
              <div v-if="planResult" class="rc-plan">
                <div class="rc-stats">
                  <div class="rc-stat"><b>{{ planResult.plan?.stats?.probes }}</b><span>探针</span></div>
                  <div class="rc-stat"><b>{{ planResult.plan?.stats?.endpoints }}</b><span>端点</span></div>
                  <div class="rc-stat"><b>{{ planResult.plan?.stats?.params }}</b><span>参数</span></div>
                </div>
                <div class="rc-hint">{{ planResult.next }}</div>
              </div>
              <div v-if="!campaignResult" class="rc-empty">
                先「仅生成计划」检查探针分布，再确认授权后开始验证。
              </div>
              <template v-else>
                <div class="rc-stats">
                  <div class="rc-stat"><b>{{ campaignResult.stats?.requests }}</b><span>请求</span></div>
                  <div class="rc-stat"><b>{{ campaignResult.stats?.anomalies }}</b><span>异常</span></div>
                  <div class="rc-stat"><b>{{ campaignResult.stats?.confirmed }}</b><span>确认</span></div>
                </div>
                <div v-if="campaignResult.error" class="rc-error">{{ campaignResult.error }}</div>
                <div v-for="f in campaignResult.findings" :key="f.id" class="rc-finding">
                  <div class="rc-finding__head">
                    <span class="rc-sev" :class="'is-' + f.severity">{{ f.severity }}</span>
                    <span class="rc-finding__title">{{ f.title }}</span>
                    <el-tag size="small" effect="plain">{{ f.cwe }}</el-tag>
                    <span class="rc-cand__conf">{{ f.confidence }}</span>
                  </div>
                  <p class="rc-finding__hypo">{{ f.hypothesis }}</p>
                  <div class="rc-finding__meta">
                    <span>{{ f.method }} {{ f.path }}</span>
                    <span>参数 <code>{{ f.param }}</code></span>
                  </div>
                  <pre class="rc-code">{{ f.payload }}</pre>
                  <div class="rc-signals">
                    <el-tag v-for="(s, i) in f.evidence?.signals || []" :key="i" size="small" type="danger" effect="plain">
                      {{ s.type }}{{ s.kind ? ':' + s.kind : '' }} (+{{ s.score }})
                    </el-tag>
                  </div>
                  <div class="rc-finding__fix">修复：{{ f.remediation }}</div>
                </div>
                <div v-if="!campaignResult.findings?.length" class="rc-empty">没有确认发现：基线稳定、对照正常，说明未触发可解释差异。</div>
              </template>
            </div>
          </div>
        </el-card>
      </el-tab-pane>

      <!-- ================= 攻击链 ================= -->
      <el-tab-pane label="攻击链" name="chain">
        <el-card shadow="never" class="rc-card">
          <template #header>
            <div class="rc-card__head">
              <span>能力图</span>
              <el-button size="small" type="primary" plain :disabled="!campaignResult?.findings?.length" @click="runChain">
                用已确认发现构建
              </el-button>
            </div>
          </template>
          <div v-if="!chainResult" class="rc-empty">先在上一步确认至少一个发现，再构建攻击链。</div>
          <template v-else>
            <div class="rc-narrative">
              <div v-for="(n, i) in chainResult.narrative" :key="i" class="rc-narrative__line">{{ n }}</div>
            </div>
            <div class="rc-chain-nodes">
              <div v-for="n in chainResult.nodes" :key="n.id" class="rc-chain-node">
                <span class="rc-chain-node__cap">{{ n.capability }}</span>
                <span class="rc-chain-node__label">{{ n.label }}</span>
                <span class="rc-hint">{{ n.cwe }} · {{ n.endpoint }}</span>
              </div>
            </div>
            <div v-if="chainResult.gaps?.length" class="rc-gaps">
              <div class="rc-gaps__title">待验证缺口</div>
              <div v-for="(g, i) in chainResult.gaps" :key="i" class="rc-gap">
                <b>{{ g.from }} → {{ g.to }}</b> · {{ g.reason }}<br />
                <span class="rc-hint">下一步：{{ g.next_probe }}</span>
              </div>
            </div>
          </template>
        </el-card>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { MagicStick } from '@element-plus/icons-vue'
import { researchApi, unwrap } from '@/api/research'

const stages = ['攻击面', '污点', '补丁差分', '定向变异', '差分验证', '攻击链']
const tab = ref('surface')

const intentText = ref('')
const intentLoading = ref(false)
const intentResult = ref(null)

const surfaceForm = reactive({ url: '', html: '', js: '', openapi: '' })
const surfaceResult = ref(null)
const surfaceLoading = ref(false)

const taintForm = reactive({ code: '', language: 'auto', filename: '' })
const taintResult = ref(null)
const taintLoading = ref(false)

const diffForm = reactive({ diff: '', message: '' })
const diffResult = ref(null)
const diffLoading = ref(false)

const campaignForm = reactive({
  target: '',
  allowlist: '',
  js: '',
  budget: 80,
  maxRequests: 120,
  allowPrivate: true,
  authorizationConfirmed: false
})
const planResult = ref(null)
const planLoading = ref(false)
const campaignResult = ref(null)
const campaignLoading = ref(false)
const chainResult = ref(null)

const findingCount = computed(() => campaignResult.value?.findings?.length || 0)

const TASK_LABELS = { ctf: 'CTF 解题', pentest: '授权渗透', audit: '源码审计', research: '漏洞研究', incident: '应急取证', question: '知识问答' }
const TARGET_LABELS = { web: 'Web', api: 'API', network: '网络', cloud: '云原生', llm: 'LLM', binary: '二进制', mobile: '移动端', source: '源码', forensics: '取证', unknown: '未知' }

function taskLabel(t) { return TASK_LABELS[t] || t }
function targetLabel(t) { return TARGET_LABELS[t] || t }

async function runIntent() {
  if (!intentText.value.trim()) {
    ElMessage.warning('先用一句话描述你要做什么')
    return
  }
  intentLoading.value = true
  try {
    intentResult.value = unwrap(await researchApi.intent({ text: intentText.value, mode: 'auto' }))
    if (intentResult.value?.clarify?.length) {
      ElMessage.info(intentResult.value.clarify[0])
    }
  } catch (e) {
    ElMessage.error(e.message || '意图解析失败')
  } finally {
    intentLoading.value = false
  }
}

async function runSurface() {
  surfaceLoading.value = true
  try {
    let openapi = null
    if (surfaceForm.openapi.trim()) {
      try { openapi = JSON.parse(surfaceForm.openapi) } catch { throw new Error('OpenAPI JSON 解析失败') }
    }
    surfaceResult.value = unwrap(await researchApi.surface({
      url: surfaceForm.url,
      html: surfaceForm.html,
      js: surfaceForm.js,
      openapi
    }))
    if (!surfaceResult.value?.endpoints?.length) ElMessage.warning('没有解析到端点，检查输入格式')
  } catch (e) {
    ElMessage.error(e.message || '攻击面解析失败')
  } finally {
    surfaceLoading.value = false
  }
}

async function runTaint() {
  if (!taintForm.code.trim()) {
    ElMessage.warning('请粘贴待分析代码')
    return
  }
  taintLoading.value = true
  try {
    taintResult.value = unwrap(await researchApi.taint({
      code: taintForm.code,
      language: taintForm.language,
      filename: taintForm.filename
    }))
  } catch (e) {
    ElMessage.error(e.message || '污点分析失败')
  } finally {
    taintLoading.value = false
  }
}

async function runDiff() {
  if (!diffForm.diff.trim()) {
    ElMessage.warning('请粘贴 unified diff')
    return
  }
  diffLoading.value = true
  try {
    diffResult.value = unwrap(await researchApi.patchDiff({
      diff: diffForm.diff,
      message: diffForm.message
    }))
  } catch (e) {
    ElMessage.error(e.message || '差分分析失败')
  } finally {
    diffLoading.value = false
  }
}

function campaignBody(extra = {}) {
  return {
    target: campaignForm.target,
    js: campaignForm.js,
    budget: campaignForm.budget,
    maxRequests: campaignForm.maxRequests,
    allowlist: campaignForm.allowlist.split(',').map(s => s.trim()).filter(Boolean),
    allowPrivate: campaignForm.allowPrivate,
    ...extra
  }
}

async function runPlan() {
  if (!campaignForm.target.trim()) {
    ElMessage.warning('请填写目标')
    return
  }
  planLoading.value = true
  try {
    planResult.value = unwrap(await researchApi.plan(campaignBody()))
  } catch (e) {
    ElMessage.error(e.message || '计划生成失败')
  } finally {
    planLoading.value = false
  }
}

async function runCampaign() {
  campaignLoading.value = true
  campaignResult.value = null
  chainResult.value = null
  try {
    campaignResult.value = unwrap(await researchApi.campaign(campaignBody({
      authorizationConfirmed: true
    })))
    if (campaignResult.value?.error) ElMessage.error(campaignResult.value.error)
    else ElMessage.success(`完成 ${campaignResult.value?.stats?.requests || 0} 次请求，确认 ${campaignResult.value?.stats?.confirmed || 0} 个发现`)
  } catch (e) {
    ElMessage.error(e.message || '验证失败')
  } finally {
    campaignLoading.value = false
  }
}

async function runChain() {
  const findings = campaignResult.value?.findings || []
  if (!findings.length) {
    ElMessage.warning('没有可用的 confirmed finding')
    return
  }
  try {
    chainResult.value = unwrap(await researchApi.chain({
      target: campaignForm.target,
      findings
    }))
  } catch (e) {
    ElMessage.error(e.message || '攻击链构建失败')
  }
}
</script>

<style scoped>
.rc { padding: 4px 2px 36px; color: var(--sx-ink, #e7edf7); }
.rc-hero { position: relative; overflow: hidden; display: flex; justify-content: space-between; gap: 24px; padding: 26px 28px; border: 1px solid var(--sx-line, rgba(148,163,184,.14)); border-radius: 18px; background: linear-gradient(135deg, rgba(21,31,50,.95), rgba(11,17,28,.92)); box-shadow: var(--sx-shadow); }
.rc-hero__glow { position: absolute; border-radius: 50%; filter: blur(70px); pointer-events: none; }
.rc-hero__glow--a { width: 320px; height: 320px; background: rgba(79,140,247,.35); top: -160px; right: 12%; }
.rc-hero__glow--b { width: 260px; height: 260px; background: rgba(34,211,238,.18); bottom: -160px; left: 4%; }
.rc-hero__content { position: relative; max-width: 760px; }
.rc-kicker { margin: 0 0 6px; font-size: 11px; letter-spacing: .18em; color: #7fb0ff; font-weight: 700; }
.rc-hero h1 { margin: 0 0 8px; font-size: 26px; letter-spacing: .01em; }
.rc-sub { margin: 0; color: var(--sx-ink-2, #9aa8bd); font-size: 13px; line-height: 1.7; }
.rc-flow { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
.rc-flow__item { display: inline-flex; align-items: center; gap: 6px; padding: 5px 10px; border: 1px solid rgba(148,163,184,.18); border-radius: 999px; font-size: 12px; color: #cbd5e1; background: rgba(15,22,35,.5); }
.rc-flow__idx { width: 16px; height: 16px; border-radius: 50%; display: grid; place-items: center; background: rgba(79,140,247,.22); color: #9dc0ff; font-size: 10px; }
.rc-hero__badge { position: relative; min-width: 104px; align-self: center; padding: 14px 18px; text-align: center; border-radius: 14px; border: 1px solid rgba(79,140,247,.35); background: rgba(79,140,247,.1); }
.rc-hero__badge-num { display: block; font-size: 30px; font-weight: 800; color: #9dc0ff; line-height: 1; }
.rc-hero__badge-label { display: block; margin-top: 6px; font-size: 11px; color: var(--sx-ink-3, #7a8aa1); }
.rc-intent { margin-top: 16px; padding: 16px; border: 1px solid var(--sx-line); border-radius: 14px; background: var(--sx-surface, #0f1623); }
.rc-intent__bar { display: flex; gap: 10px; }
.rc-intent__bar :deep(.el-input) { flex: 1; }
.rc-intent__result { margin-top: 12px; padding-top: 12px; border-top: 1px dashed var(--sx-line); }
.rc-intent__headline { font-size: 14px; font-weight: 600; color: #dbe7fb; }
.rc-intent__detail { margin-top: 4px; color: var(--sx-ink-2); font-size: 12.5px; line-height: 1.65; }
.rc-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.rc-collapse { margin-top: 10px; border: none; }
.rc-step { display: flex; gap: 10px; padding: 6px 0; }
.rc-step__dot { width: 6px; height: 6px; margin-top: 6px; border-radius: 50%; background: var(--sx-primary, #4f8cf7); flex: none; }
.rc-step__action { font-size: 13px; color: #dce7f8; }
.rc-step__meta { margin-top: 2px; font-size: 11.5px; color: var(--sx-ink-3); line-height: 1.55; }
.rc-tabs { margin-top: 16px; }
.rc-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.25fr); gap: 16px; align-items: start; }
.rc-card { border-radius: 14px; border: 1px solid var(--sx-line); background: var(--sx-surface); }
.rc-card__head { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.rc-hint { color: var(--sx-ink-3); font-size: 11.5px; }
.rc-empty { padding: 26px 8px; text-align: center; color: var(--sx-ink-3); font-size: 12.5px; }
.rc-stats { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; }
.rc-stat { min-width: 86px; padding: 8px 12px; border-radius: 10px; background: var(--sx-surface-2, #131c2c); border: 1px solid var(--sx-line); text-align: center; }
.rc-stat b { display: block; font-size: 20px; color: #cfe0ff; line-height: 1.1; }
.rc-stat span { font-size: 11px; color: var(--sx-ink-3); }
.rc-ep-list { display: flex; flex-direction: column; gap: 8px; max-height: 520px; overflow: auto; padding-right: 4px; }
.rc-ep { padding: 10px 12px; border-radius: 10px; border: 1px solid var(--sx-line); background: rgba(19,28,44,.6); }
.rc-ep__head { display: flex; align-items: center; gap: 10px; }
.rc-method { flex: none; min-width: 52px; text-align: center; padding: 2px 8px; border-radius: 6px; font-size: 11px; font-weight: 700; letter-spacing: .04em; background: rgba(79,140,247,.16); color: #9dc0ff; }
.rc-method.is-post, .rc-method.is-put, .rc-method.is-patch { background: rgba(251,191,36,.14); color: #fcd34d; }
.rc-method.is-delete { background: rgba(248,113,113,.14); color: #fca5a5; }
.rc-ep__path { flex: 1; font-size: 12.5px; color: #dbe7fb; word-break: break-all; }
.rc-ep__score { font-variant-numeric: tabular-nums; font-size: 13px; color: #9dc0ff; font-weight: 700; }
.rc-ep__params { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 8px; }
.rc-flow-row { padding: 10px 0; border-bottom: 1px dashed var(--sx-line); }
.rc-flow-row:last-child { border-bottom: none; }
.rc-flow-row__top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.rc-sev { padding: 2px 8px; border-radius: 999px; font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: .04em; }
.rc-sev.is-critical { background: rgba(248,113,113,.18); color: #fca5a5; }
.rc-sev.is-high { background: rgba(251,146,60,.16); color: #fdba74; }
.rc-sev.is-medium { background: rgba(251,191,36,.14); color: #fcd34d; }
.rc-sev.is-low { background: rgba(148,163,184,.14); color: #cbd5e1; }
.rc-line { margin-left: auto; color: var(--sx-ink-3); font-size: 11px; }
.rc-code { margin: 8px 0 0; padding: 9px 11px; border-radius: 8px; background: rgba(5,9,16,.72); border: 1px solid rgba(148,163,184,.1); color: #c7d5ea; font-size: 11.5px; line-height: 1.6; overflow: auto; max-height: 180px; white-space: pre-wrap; word-break: break-word; }
.rc-code--old { background: rgba(127,29,29,.14); border-color: rgba(248,113,113,.18); color: #fecaca; }
.rc-flow-row__meta { margin-top: 6px; color: var(--sx-ink-3); font-size: 11px; }
.rc-cand { padding: 12px 0; border-bottom: 1px dashed var(--sx-line); }
.rc-cand__head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.rc-cand__conf { margin-left: auto; font-size: 11.5px; color: #9dc0ff; }
.rc-cand__file { margin-top: 6px; font-family: var(--sx-font-mono, ui-monospace, SFMono-Regular, Menlo, monospace); font-size: 11.5px; color: #93b8ff; }
.rc-cand__why { margin: 6px 0 0; color: var(--sx-ink-2); font-size: 12.5px; line-height: 1.6; }
.rc-cand__probe { margin-top: 8px; font-size: 11.5px; color: #fcd34d; }
.rc-campaign__grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr); gap: 20px; }
.rc-campaign__row { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.rc-switches { display: flex; gap: 16px; flex-wrap: wrap; margin: 2px 0 14px; }
.rc-campaign__actions { display: flex; gap: 10px; }
.rc-plan { padding: 10px; border-radius: 10px; background: var(--sx-surface-2); border: 1px solid var(--sx-line); margin-bottom: 12px; }
.rc-finding { padding: 12px; margin-bottom: 10px; border-radius: 10px; border: 1px solid rgba(248,113,113,.18); background: rgba(127,29,29,.08); }
.rc-finding__head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.rc-finding__title { font-size: 13px; font-weight: 600; color: #f3d6d6; }
.rc-finding__hypo { margin: 7px 0 4px; color: var(--sx-ink-2); font-size: 12.5px; line-height: 1.6; }
.rc-finding__meta { display: flex; gap: 12px; flex-wrap: wrap; color: var(--sx-ink-3); font-size: 11.5px; }
.rc-signals { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 8px; }
.rc-finding__fix { margin-top: 8px; font-size: 11.5px; color: #86efac; }
.rc-narrative { display: flex; flex-direction: column; gap: 8px; margin-bottom: 14px; }
.rc-narrative__line { padding: 8px 12px; border-left: 2px solid var(--sx-primary); background: rgba(79,140,247,.07); border-radius: 0 8px 8px 0; font-size: 12.5px; color: #d5e3f7; }
.rc-chain-nodes { display: flex; flex-wrap: wrap; gap: 8px; }
.rc-chain-node { display: flex; flex-direction: column; gap: 3px; padding: 10px 12px; border-radius: 10px; border: 1px solid var(--sx-line); background: var(--sx-surface-2); }
.rc-chain-node__cap { font-size: 12px; font-weight: 700; color: #9dc0ff; }
.rc-chain-node__label { font-size: 12px; color: #dbe7fb; }
.rc-gaps { margin-top: 16px; }
.rc-gaps__title { font-size: 13px; font-weight: 600; margin-bottom: 8px; color: #fcd34d; }
.rc-gap { padding: 9px 11px; margin-bottom: 7px; border-radius: 8px; border: 1px solid rgba(251,191,36,.16); background: rgba(251,191,36,.05); font-size: 12px; color: var(--sx-ink-2); line-height: 1.6; }
.rc-error { padding: 10px; border-radius: 8px; background: rgba(248,113,113,.1); color: #fca5a5; font-size: 12px; margin-bottom: 10px; }
@media (max-width: 1100px) {
  .rc-grid, .rc-campaign__grid { grid-template-columns: 1fr; }
  .rc-hero { flex-direction: column; }
  .rc-hero__badge { align-self: flex-start; }
}
@media (max-width: 720px) {
  .rc-hero { padding: 20px; }
  .rc-intent__bar { flex-direction: column; }
  .rc-campaign__row { grid-template-columns: 1fr; }
}
</style>
