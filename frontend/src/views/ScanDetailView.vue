<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <button type="button" class="back-link" @click="$router.push('/scans')">
          <el-icon><ArrowLeft /></el-icon> 扫描任务
        </button>
        <h1 class="page-title" data-test="scan-title">{{ task?.taskName || `扫描任务 #${taskId}` }}</h1>
        <p class="page-sub">
          {{ task?.target || '—' }} · {{ scanTypeLabel(task?.scanType) }} · #{{ taskId }}
        </p>
      </div>
      <div class="page-head__actions">
        <el-button :icon="Refresh" :loading="loading" @click="load()">刷新</el-button>
        <el-button v-if="isActive" type="danger" plain @click="stopTask">停止任务</el-button>
        <el-tooltip :disabled="canImport" content="任务完成后才能从结果入库" placement="bottom">
          <span>
            <el-button
              type="primary"
              :icon="Download"
              :loading="importing"
              :disabled="!canImport"
              data-test="import-vulns"
              @click="importVulns"
            >
              一键入库漏洞
            </el-button>
          </span>
        </el-tooltip>
      </div>
    </header>

    <div v-if="error" class="inline-error" data-test="scan-detail-error">
      <span>{{ error }}</span>
      <el-button link type="primary" @click="load()">重试</el-button>
    </div>

    <div v-if="importSummary" class="notice" data-test="import-result">{{ importSummary }}</div>

    <div v-if="loading && !task" class="skeleton-list">
      <div v-for="i in 3" :key="i" class="skeleton-row"></div>
    </div>

    <template v-else-if="task">
      <section class="surface surface-pad">
        <div class="section-head">
          <div>
            <h2 class="section-title">概览</h2>
            <p class="section-sub">状态每 5 秒刷新；任务进入终态后停止轮询。</p>
          </div>
          <span class="status" :class="`status--${statusKind(task.status)}`">
            <i class="status__dot"></i>{{ statusLabel(task.status) }}
          </span>
        </div>

        <el-progress
          :percentage="progress"
          :status="task.status === 'FAILED' ? 'exception' : undefined"
          :stroke-width="6"
          style="margin-bottom: 16px"
        />

        <dl class="fact-grid">
          <div><dt>类型</dt><dd>{{ scanTypeLabel(task.scanType) }}</dd></div>
          <div><dt>目标</dt><dd class="mono">{{ task.target || '—' }}</dd></div>
          <div><dt>创建时间</dt><dd>{{ formatTime(task.createTime) }}</dd></div>
          <div><dt>更新时间</dt><dd>{{ formatTime(task.updateTime) }}</dd></div>
          <div><dt>自动报告</dt><dd>{{ task.autoReport ? '是' : '否' }}</dd></div>
          <div><dt>任务 ID</dt><dd class="mono">{{ task.id }}</dd></div>
        </dl>

        <div v-if="task.errorMsg" class="inline-error" style="margin-top: 16px" data-test="scan-fail-reason">
          <span>失败原因：{{ task.errorMsg }}</span>
        </div>
      </section>

      <section class="surface surface-pad" style="margin-top: 16px">
        <el-tabs v-model="activeTab">
          <el-tab-pane label="发现" name="findings">
            <div v-if="!findings.length" class="empty-state" data-test="findings-empty">
              <p class="empty-state__title">还没有发现</p>
              <p class="empty-state__text">这里只列出发现项；敏感文件、路径命中等信息类结果在对应的类型标签页中显示。</p>
            </div>
            <el-table v-else :data="findings" style="width: 100%" row-key="__key">
              <el-table-column label="等级" width="90">
                <template #default="{ row }">
                  <span class="level" :class="`level--${row.level.toLowerCase()}`">{{ levelLabel(row.level) }}</span>
                </template>
              </el-table-column>
              <el-table-column prop="vulnName" label="发现" min-width="240" show-overflow-tooltip />
              <el-table-column prop="description" label="说明" min-width="260" show-overflow-tooltip />
              <el-table-column prop="evidence" label="证据" min-width="200" show-overflow-tooltip />
            </el-table>
          </el-tab-pane>

          <el-tab-pane v-if="typeTab" :label="typeTab.label" name="typed">
            <template v-if="task.scanType === 'http_header'">
              <div class="chips">
                <span class="chip">安全评分 <b>{{ result.score ?? '—' }}</b></span>
                <span class="chip">检查头部 <b>{{ result.total_headers ?? headerFindings.length }}</b></span>
              </div>
              <el-table :data="headerFindings" style="width: 100%">
                <el-table-column prop="header" label="Header" min-width="220" />
                <el-table-column prop="status" label="状态" width="110">
                  <template #default="{ row }">{{ headerStatusLabel(row.status) }}</template>
                </el-table-column>
                <el-table-column prop="description" label="说明" min-width="220" show-overflow-tooltip />
                <el-table-column prop="recommendation" label="修复建议" min-width="220" show-overflow-tooltip />
              </el-table>
            </template>

            <template v-else-if="task.scanType === 'sensitive_file'">
              <div class="chips">
                <span class="chip">测试路径 <b>{{ result.total_tested ?? '—' }}</b></span>
                <span class="chip">命中文件 <b>{{ foundFiles.length }}</b></span>
              </div>
              <el-table :data="foundFiles" style="width: 100%" empty-text="未发现敏感文件命中">
                <el-table-column prop="path" label="路径" min-width="220" />
                <el-table-column prop="url" label="URL" min-width="280" show-overflow-tooltip />
                <el-table-column prop="size" label="大小(字节)" width="120" />
              </el-table>
            </template>

            <template v-else-if="task.scanType === 'dir_scan'">
              <div class="chips">
                <span class="chip">测试路径 <b>{{ result.total_tested ?? '—' }}</b></span>
                <span class="chip">命中路径 <b>{{ foundPaths.length }}</b></span>
              </div>
              <el-table :data="foundPaths" style="width: 100%" empty-text="未发现可访问路径">
                <el-table-column prop="path" label="路径" min-width="200" />
                <el-table-column prop="status_code" label="状态码" width="100" />
                <el-table-column prop="title" label="标题" min-width="200" show-overflow-tooltip />
                <el-table-column prop="category" label="分类" width="130" />
              </el-table>
            </template>

            <template v-else-if="task.scanType === 'web_fingerprint'">
              <dl class="fact-grid">
                <div><dt>CMS</dt><dd>{{ result.cms || '未识别' }}</dd></div>
                <div><dt>框架</dt><dd>{{ result.framework || '未识别' }}</dd></div>
                <div><dt>服务端</dt><dd>{{ result.server || '未识别' }}</dd></div>
                <div><dt>语言</dt><dd>{{ result.language || '未识别' }}</dd></div>
                <div><dt>状态码</dt><dd>{{ result.status_code ?? '—' }}</dd></div>
                <div><dt>页面标题</dt><dd>{{ result.title || '—' }}</dd></div>
              </dl>
              <el-table :data="fingerprintMatches" style="width: 100%" empty-text="没有指纹命中">
                <el-table-column prop="name" label="指纹" min-width="200" />
                <el-table-column prop="category" label="类别" width="140" />
                <el-table-column prop="confidence" label="置信度" width="120">
                  <template #default="{ row }">{{ row.confidence ?? '—' }}</template>
                </el-table-column>
              </el-table>
            </template>

            <template v-else-if="task.scanType === 'port_scan'">
              <div v-if="result.is_cidr" class="small" style="margin-bottom: 10px">
                网段扫描：{{ result.discovered_hosts ?? '—' }} 个存活目标
              </div>
              <el-table :data="portRows" style="width: 100%" empty-text="没有开放端口">
                <el-table-column prop="host" label="主机" min-width="180" />
                <el-table-column prop="port" label="端口" width="100" />
                <el-table-column prop="service" label="服务" width="140" />
                <el-table-column prop="banner" label="Banner" min-width="220" show-overflow-tooltip />
              </el-table>
            </template>

            <template v-else-if="task.scanType === 'subdomain_scan'">
              <div class="chips">
                <span class="chip">测试 <b>{{ result.total_tested ?? '—' }}</b></span>
                <span class="chip">发现 <b>{{ result.total_found ?? subdomains.length }}</b></span>
                <span class="chip">可接管 <b>{{ result.takeover_count ?? '—' }}</b></span>
              </div>
              <el-table :data="subdomains" style="width: 100%" empty-text="未发现子域名">
                <el-table-column prop="domain" label="子域名" min-width="220" />
                <el-table-column prop="ip" label="IP" width="160" />
                <el-table-column label="来源" min-width="160">
                  <template #default="{ row }">{{ (row.sources || []).join(', ') || '—' }}</template>
                </el-table-column>
              </el-table>
            </template>

            <template v-else-if="task.scanType === 'api_route'">
              <div class="chips">
                <span class="chip">接口 <b>{{ result.total_found ?? foundRoutes.length }}</b></span>
              </div>
              <el-table :data="foundRoutes" style="width: 100%" empty-text="未发现接口路由">
                <el-table-column prop="path" label="路径" min-width="260" />
                <el-table-column prop="classification" label="分类" width="150" />
                <el-table-column label="来源" min-width="160">
                  <template #default="{ row }">{{ (row.sources || []).join(', ') || '—' }}</template>
                </el-table-column>
              </el-table>
            </template>

            <template v-else-if="task.scanType === 'cookie_audit'">
              <div class="chips">
                <span class="chip">问题 <b>{{ result.total_issues ?? cookieIssues.length }}</b></span>
              </div>
              <el-table :data="cookieIssues" style="width: 100%" empty-text="Cookie 安全配置良好">
                <el-table-column prop="cookie" label="Cookie" min-width="180" />
                <el-table-column prop="issue" label="问题" min-width="260" show-overflow-tooltip />
                <el-table-column prop="risk" label="风险" width="110">
                  <template #default="{ row }">{{ levelLabel(row.risk) }}</template>
                </el-table-column>
              </el-table>
            </template>

            <template v-else-if="task.scanType === 'config_check'">
              <div class="chips">
                <span class="chip">测试项 <b>{{ result.total_tested ?? '—' }}</b></span>
                <span class="chip">风险 <b>{{ configFindings.length }}</b></span>
              </div>
              <el-table :data="configFindings" style="width: 100%" empty-text="未发现配置风险">
                <el-table-column prop="path" label="路径" min-width="180" />
                <el-table-column prop="detail" label="风险" min-width="240" show-overflow-tooltip />
                <el-table-column prop="severity" label="级别" width="110">
                  <template #default="{ row }">{{ levelLabel(row.severity) }}</template>
                </el-table-column>
                <el-table-column prop="fix" label="修复建议" min-width="220" show-overflow-tooltip />
              </el-table>
            </template>

            <template v-else>
              <el-table :data="genericRows" style="width: 100%" empty-text="没有结构化结果">
                <el-table-column prop="key" label="字段" min-width="180" />
                <el-table-column prop="value" label="值" min-width="320" show-overflow-tooltip />
              </el-table>
            </template>
          </el-tab-pane>

          <el-tab-pane label="爬虫" name="crawler">
            <div class="chips">
              <span class="chip">页面 <b>{{ crawlerPages.length }}</b></span>
              <span class="chip">接口 <b>{{ crawlerApi.length }}</b></span>
              <span class="chip">JS <b>{{ crawlerJs.length }}</b></span>
              <span class="chip">敏感路径 <b>{{ crawlerSensitive.length }}</b></span>
              <span v-if="crawlerSource" class="chip">来源 <b>{{ crawlerSource }}</b></span>
            </div>

            <div v-if="crawlerLoading" class="skeleton-list">
              <div v-for="i in 3" :key="i" class="skeleton-row"></div>
            </div>
            <div v-else-if="crawlerError" class="inline-error" role="alert" data-test="crawler-error">
              <span>{{ crawlerError }}</span>
              <el-button link type="primary" @click="retryCrawler">重试</el-button>
            </div>
            <div v-else-if="!crawlerPages.length && !crawlerAllFindings.length" class="empty-state" data-test="crawler-empty">
              <span class="empty-state__icon"><el-icon><Connection /></el-icon></span>
              <p class="empty-state__title">还没有爬虫结果</p>
              <p class="empty-state__text">用 web_crawler 类型扫描后，页面、接口、JS 和敏感路径会汇总在这里。</p>
            </div>
            <template v-else>
              <h3 class="subhead">页面</h3>
              <el-table :data="crawlerPages" style="width: 100%" max-height="280" empty-text="没有页面">
                <el-table-column prop="url" label="URL" min-width="320" show-overflow-tooltip />
                <el-table-column prop="status" label="状态码" width="100">
                  <template #default="{ row }">{{ row.status ?? row.statusCode ?? '—' }}</template>
                </el-table-column>
                <el-table-column prop="title" label="标题" min-width="200" show-overflow-tooltip />
                <el-table-column prop="depth" label="深度" width="90">
                  <template #default="{ row }">{{ row.depth ?? '—' }}</template>
                </el-table-column>
              </el-table>

              <h3 class="subhead">接口</h3>
              <el-table :data="crawlerApi" style="width: 100%" max-height="240" empty-text="没有接口">
                <el-table-column prop="value" label="路径" min-width="280" show-overflow-tooltip />
                <el-table-column prop="sourceUrl" label="来源" min-width="220" show-overflow-tooltip />
                <el-table-column prop="riskLevel" label="风险" width="110" />
              </el-table>

              <h3 class="subhead">JS 文件</h3>
              <el-table :data="crawlerJs" style="width: 100%" max-height="200" empty-text="没有 JS 文件">
                <el-table-column prop="value" label="URL" min-width="320" show-overflow-tooltip />
                <el-table-column prop="riskLevel" label="风险" width="110" />
              </el-table>

              <h3 class="subhead">敏感路径</h3>
              <el-table :data="crawlerSensitive" style="width: 100%" max-height="200" empty-text="没有敏感路径">
                <el-table-column prop="value" label="路径" min-width="320" show-overflow-tooltip />
                <el-table-column prop="riskLevel" label="风险" width="110" />
              </el-table>
            </template>
          </el-tab-pane>

          <el-tab-pane label="原始结果" name="raw">
            <pre class="code-block">{{ rawJson }}</pre>
          </el-tab-pane>
        </el-tabs>
      </section>
    </template>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ArrowLeft, Connection, Download, Refresh } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { getCrawlerFindings, getCrawlerPages, getScanTask, listCrawlerTasks, scanTypeLabel, stopScanTask } from '@/api/scan'
import { importVulnsFromScan } from '@/api/vuln'
import { formatTime } from '@/utils/taskState'

const POLL_MS = 5000

const route = useRoute()
const taskId = computed(() => route?.params?.id)

const task = ref(null)
const loading = ref(false)
const error = ref('')
const activeTab = ref('findings')
const importing = ref(false)
const importSummary = ref('')

const crawlerPages = ref([])
const crawlerFindings = ref([])
const crawlerSource = ref('')
const crawlerLoading = ref(false)
const crawlerLoaded = ref(false)
const crawlerError = ref('')

let timer = null

const result = computed(() => {
  const raw = task.value?.resultJson
  if (!raw) return {}
  if (typeof raw === 'object') return raw
  try {
    return JSON.parse(raw)
  } catch {
    return {}
  }
})

const rawJson = computed(() => {
  const raw = task.value?.resultJson
  if (!raw) return '任务还没有结果。'
  if (typeof raw === 'object') return JSON.stringify(raw, null, 2)
  try {
    return JSON.stringify(JSON.parse(raw), null, 2)
  } catch {
    return String(raw)
  }
})

const progress = computed(() => {
  const n = Number(task.value?.progress)
  return Number.isFinite(n) ? Math.max(0, Math.min(100, Math.round(n))) : 0
})

const isActive = computed(() => ['RUNNING', 'WAITING'].includes(task.value?.status))
const canImport = computed(() => task.value?.status === 'FINISHED')

const TYPE_TABS = {
  http_header: '安全头',
  sensitive_file: '敏感文件',
  dir_scan: '路径',
  web_fingerprint: '指纹',
  port_scan: '端口',
  subdomain_scan: '子域名',
  api_route: '接口',
  cookie_audit: 'Cookie',
  config_check: '配置',
  service_version: '端口',
  os_fingerprint: '端口',
  alive_detect: '端口'
}

const typeTab = computed(() => {
  const label = TYPE_TABS[task.value?.scanType]
  return label ? { label } : null
})

/* ---------------- findings ---------------- */

function normalizeLevel(value) {
  const raw = String(value ?? '').trim().toUpperCase()
  if (['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'].includes(raw)) return raw
  if (raw === 'INFO') return 'INFO'
  const cn = { 严重: 'CRITICAL', 高危: 'HIGH', 高: 'HIGH', 中危: 'MEDIUM', 中: 'MEDIUM', 低危: 'LOW', 低: 'LOW', 信息: 'INFO' }
  return cn[String(value ?? '').trim()] || cn[raw] || 'UNKNOWN'
}

function levelLabel(value) {
  return { CRITICAL: '严重', HIGH: '高危', MEDIUM: '中危', LOW: '低危', INFO: '信息', UNKNOWN: '未知' }[normalizeLevel(value)]
}

function stringifyEvidence(value) {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

function normalizeFinding(item) {
  if (item === null || item === undefined) return null
  if (typeof item !== 'object') {
    return { vulnName: String(item), level: 'UNKNOWN', description: '', evidence: '' }
  }
  const name =
    item.vuln_name ||
    item.vulnName ||
    item.header ||
    item.name ||
    item.url ||
    item.path ||
    item.value ||
    '发现项'
  return {
    vulnName: String(name),
    level: normalizeLevel(item.level ?? item.severity ?? item.risk ?? item.risk_level),
    description: item.description || item.detail || item.issue || item.risk_description || item.recommendation || '',
    evidence: stringifyEvidence(item.evidence ?? item.value ?? item.url ?? item.path ?? '')
  }
}

const findings = computed(() => {
  const r = result.value || {}
  const out = []

  const list = r.findings || r.vulnerabilities
  if (Array.isArray(list) && list.length) {
    for (const item of list) {
      // http_header 的 findings 里 valid 项不算问题
      if (item && typeof item === 'object' && item.status === 'valid') continue
      const normalized = normalizeFinding(item)
      if (normalized) out.push(normalized)
    }
  }

  // 漏洞引擎的单条结果形态：{ vuln_name, level, detail, evidence }
  if (r.vuln_name && !list) {
    out.push({
      vulnName: String(r.vuln_name),
      level: normalizeLevel(r.level),
      description: r.detail || '',
      evidence: stringifyEvidence(r.evidence)
    })
  }

  if (Array.isArray(r.issues)) {
    for (const issue of r.issues) {
      out.push({
        vulnName: `Cookie 问题: ${issue.cookie || 'ALL'}`,
        level: normalizeLevel(issue.risk),
        description: issue.issue || '',
        evidence: ''
      })
    }
  }
  return out.map((item, index) => ({ ...item, __key: `${index}-${item.vulnName}` }))
})

/* ---------------- 类型专属数据 ---------------- */

const headerFindings = computed(() => {
  const r = result.value || {}
  if (Array.isArray(r.missing_headers) || Array.isArray(r.present_headers)) {
    const missing = (r.missing_headers || []).map((h) => ({ ...h, status: 'missing' }))
    const present = (r.present_headers || []).map((h) => ({ ...h, status: 'valid' }))
    return [...missing, ...present]
  }
  return Array.isArray(r.findings) ? r.findings : []
})

function headerStatusLabel(status) {
  return { missing: '缺失', invalid: '配置错误', valid: '已配置' }[status] || status || '—'
}

const foundFiles = computed(() => (Array.isArray(result.value?.found_files) ? result.value.found_files : []))
const foundPaths = computed(() => (Array.isArray(result.value?.found_paths) ? result.value.found_paths : []))
const fingerprintMatches = computed(() => (Array.isArray(result.value?.all_matches) ? result.value.all_matches : []))
const subdomains = computed(() => (Array.isArray(result.value?.subdomains) ? result.value.subdomains : []))
const foundRoutes = computed(() => (Array.isArray(result.value?.found_routes) ? result.value.found_routes : []))
const cookieIssues = computed(() => (Array.isArray(result.value?.issues) ? result.value.issues : []))
const configFindings = computed(() => (Array.isArray(result.value?.findings) ? result.value.findings : []))

const portRows = computed(() => {
  const r = result.value || {}
  const rows = []
  const pushPorts = (host, ports) => {
    for (const port of ports || []) {
      if (port && typeof port === 'object') {
        rows.push({
          host,
          port: port.port ?? port.number ?? '—',
          service: port.service || port.name || '—',
          banner: port.banner || port.version || ''
        })
      } else {
        rows.push({ host, port, service: '—', banner: '' })
      }
    }
  }
  if (Array.isArray(r.targets)) {
    for (const target of r.targets) pushPorts(target.target || target.host || '—', target.open_ports)
  } else if (Array.isArray(r.services)) {
    for (const item of r.services) {
      rows.push({
        host: r.target || task.value?.target || '—',
        port: item.port ?? '—',
        service: item.service || '—',
        banner: item.version || item.banner || ''
      })
    }
  } else {
    pushPorts(r.target || task.value?.target || '—', r.open_ports)
  }
  return rows
})

const genericRows = computed(() =>
  Object.entries(result.value || {}).map(([key, value]) => ({
    key,
    value: typeof value === 'object' ? JSON.stringify(value) : String(value)
  }))
)

/* ---------------- 爬虫数据 ---------------- */

function mapCrawlFinding(item) {
  return {
    value: item.value ?? item.url ?? item.path ?? '',
    sourceUrl: item.sourceUrl ?? item.source_url ?? item.source ?? '',
    riskLevel: item.riskLevel ?? item.risk_level ?? item.risk ?? ''
  }
}

const crawlerAllFindings = computed(() => crawlerFindings.value || [])

function findingsByType(type) {
  return crawlerAllFindings.value
    .filter((item) => String(item.findingType ?? item.type ?? '').toUpperCase() === type)
    .map(mapCrawlFinding)
}

const crawlerApi = computed(() => {
  if (crawlerAllFindings.value.length) return findingsByType('API')
  return (Array.isArray(result.value?.api_routes) ? result.value.api_routes : []).map(mapCrawlFinding)
})

const crawlerJs = computed(() => {
  if (crawlerAllFindings.value.length) return findingsByType('JS')
  return (Array.isArray(result.value?.js_files) ? result.value.js_files : []).map((url) => ({
    value: url,
    sourceUrl: '',
    riskLevel: ''
  }))
})

const crawlerSensitive = computed(() => {
  if (crawlerAllFindings.value.length) return findingsByType('SENSITIVE')
  return (Array.isArray(result.value?.sensitive_paths) ? result.value.sensitive_paths : []).map(mapCrawlFinding)
})

async function loadCrawler() {
  if (crawlerLoading.value || crawlerLoaded.value) return
  crawlerLoading.value = true
  crawlerError.value = ''
  let requestError = null
  try {
    // 爬虫结果落在 crawl_task，按 scanTaskId 反查；接口不可用（无 asset:list）时回退 result_json
    const res = await listCrawlerTasks({ pageNum: 1, pageSize: 50 }, { silent: true })
    const records = res?.data?.records || []
    const matched = records.find((item) => String(item.scanTaskId ?? '') === String(taskId.value))
    if (matched?.id) {
      const [pagesRes, findingsRes] = await Promise.all([
        getCrawlerPages(matched.id, { silent: true }),
        getCrawlerFindings(matched.id, undefined, { silent: true })
      ])
      crawlerPages.value = Array.isArray(pagesRes?.data) ? pagesRes.data : []
      crawlerFindings.value = Array.isArray(findingsRes?.data) ? findingsRes.data : []
      crawlerSource.value = 'crawler'
      return
    }
  } catch (e) {
    requestError = e
  } finally {
    crawlerLoading.value = false
    crawlerLoaded.value = true
  }

  const r = result.value || {}
  // 只有爬虫形态的结果才回退到 result_json；其它类型（如 http_header 的 findings）不能当爬虫数据
  const looksLikeCrawlResult = Boolean(
    r.findings_summary || r.pages || r.api_routes || r.js_files || r.sensitive_paths
  )
  if (!looksLikeCrawlResult) {
    crawlerPages.value = []
    crawlerFindings.value = []
    crawlerSource.value = ''
    if (requestError) crawlerError.value = requestError?.message || '爬虫结果加载失败'
    return
  }
  crawlerPages.value = Array.isArray(r.pages) ? r.pages : []
  crawlerFindings.value = Array.isArray(r.findings) ? r.findings : []
  crawlerSource.value = 'result_json'
}

function retryCrawler() {
  crawlerLoaded.value = false
  crawlerError.value = ''
  loadCrawler()
}

/* ---------------- 主流程 ---------------- */

function statusLabel(value) {
  return (
    { WAITING: '等待中', RUNNING: '执行中', FINISHED: '已完成', FAILED: '失败', STOPPED: '已停止' }[value] ||
    value ||
    '—'
  )
}

function statusKind(value) {
  if (value === 'RUNNING' || value === 'WAITING') return 'running'
  if (value === 'FINISHED') return 'done'
  if (value === 'FAILED') return 'failed'
  return 'stopped'
}

async function load(silent = false) {
  if (!silent) loading.value = true
  error.value = ''
  try {
    const res = await getScanTask(taskId.value, silent ? { silent: true } : {})
    task.value = res?.data || null
    if (task.value && !isActive.value) stopPolling()
    // 爬虫类任务直接预取爬虫结果，切 tab 不用等
    if (task.value?.scanType === 'web_crawler') loadCrawler()
  } catch (e) {
    if (!silent) {
      error.value = e?.message || '扫描任务加载失败'
      task.value = null
    }
  } finally {
    loading.value = false
  }
}

async function stopTask() {
  try {
    await stopScanTask(taskId.value)
    ElMessage.success('已请求停止')
    await load()
  } catch (e) {
    ElMessage.error(e?.message || '停止失败')
  }
}

async function importVulns() {
  importing.value = true
  importSummary.value = ''
  try {
    const res = await importVulnsFromScan(taskId.value)
    const data = res?.data || {}
    importSummary.value = `入库完成：新增 ${data.imported ?? 0} 条，跳过 ${data.skipped ?? 0} 条（任务 #${data.taskId ?? taskId.value}）`
    ElMessage.success(importSummary.value)
  } catch (e) {
    ElMessage.error(e?.message || '入库失败')
  } finally {
    importing.value = false
  }
}

function startPolling() {
  stopPolling()
  timer = setInterval(() => {
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
    if (!isActive.value) return
    load(true)
  }, POLL_MS)
}

function stopPolling() {
  if (timer) clearInterval(timer)
  timer = null
}

watch(activeTab, (next) => {
  if (next === 'crawler') loadCrawler()
})

onMounted(async () => {
  await load()
  startPolling()
  if (activeTab.value === 'crawler') loadCrawler()
})

onBeforeUnmount(stopPolling)
</script>

<style scoped>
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
.fact-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px 20px;
  margin: 0;
}
.fact-grid > div { display: flex; flex-direction: column; gap: 3px; }
.fact-grid dt { color: var(--text-3); font-size: 11.5px; }
.fact-grid dd { margin: 0; color: var(--text); font-size: 13px; }
.chips { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
.chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border-radius: 6px;
  background: var(--fill);
  color: var(--text-2);
  font-size: 12px;
}
.chip b { color: var(--text); font-weight: 600; }
.level { display: inline-flex; padding: 2px 7px; border-radius: 5px; font-size: 11px; font-weight: 600; }
.level--critical { background: rgba(215, 0, 21, 0.1); color: var(--red); }
.level--high { background: rgba(178, 80, 0, 0.1); color: var(--orange); }
.level--medium { background: rgba(180, 130, 0, 0.1); color: #8a6100; }
.level--low { background: var(--fill); color: var(--text-2); }
.level--unknown { background: var(--fill); color: var(--text-3); }
.level--info { background: var(--fill); color: var(--text-2); }
.subhead { margin: 18px 0 8px; font-size: 13px; font-weight: 600; }
.code-block {
  margin: 0;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-2);
  color: var(--text-2);
  font-family: var(--mono);
  font-size: 11px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 520px;
  overflow: auto;
}
.notice {
  padding: 10px 12px;
  margin-bottom: 16px;
  border: 1px solid rgba(0, 113, 227, 0.2);
  border-radius: 8px;
  background: var(--blue-soft);
  color: var(--text);
  font-size: 12.5px;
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
.skeleton-list { display: flex; flex-direction: column; gap: 10px; }
.skeleton-row { height: 56px; border-radius: 8px; background: var(--fill); animation: pulse 1.4s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.55; } }
@media (max-width: 900px) {
  .fact-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
