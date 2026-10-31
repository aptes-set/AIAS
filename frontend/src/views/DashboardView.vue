<template>
  <div class="sx-dashboard">
    <!-- ===================== 页头 ===================== -->
    <header class="sx-page-head">
      <div class="sx-page-head__main">
        <p class="sx-eyebrow">Security Operations Center</p>
        <h1 class="sx-page-title">安全运营概览</h1>
        <p class="sx-page-sub">
          欢迎回来，{{ displayName }}
          <span class="sx-dot-sep" aria-hidden="true">·</span>
          实时汇总资产、扫描任务与漏洞风险
        </p>
      </div>

      <div class="sx-page-actions">
        <span class="sx-updated" :class="{ 'is-paused': !isPageVisible }">
          <i class="sx-updated__dot" aria-hidden="true"></i>
          <template v-if="!isPageVisible">自动刷新已暂停</template>
          <template v-else-if="lastUpdatedText">最后更新 {{ lastUpdatedText }}</template>
          <template v-else>等待数据</template>
        </span>
        <el-button size="small" @click="router.push('/reports')">扫描报告</el-button>
        <el-button
          size="small"
          type="primary"
          :icon="Refresh"
          :loading="refreshing"
          aria-label="刷新仪表盘数据"
          @click="refreshAll"
        >
          刷新
        </el-button>
      </div>
    </header>

    <section class="aias-command-band" aria-label="AIAS command status">
      <div><strong>AIAS 7.0</strong> / UNIFIED SECURITY OPERATIONS</div>
      <div><span class="is-live">LIVE</span> · PC COMMAND CENTER · P1–P7</div>
      <div>WORKSPACE / {{ displayName }}</div>
    </section>

    <!-- 统计接口失败提示 -->
    <div v-if="statsState === 'error'" class="sx-alert" role="alert">
      <el-icon :size="14"><WarningFilled /></el-icon>
      <span>KPI 统计加载失败，部分数据可能不可用。</span>
      <el-button link type="primary" @click="retryStats">重试</el-button>
    </div>

    <!-- ===================== KPI ===================== -->
    <section class="sx-grid" aria-label="关键指标">
      <StatCard
        class="sx-span-3"
        label="高危漏洞"
        :value="highRiskCount"
        unit="个"
        :icon="Warning"
        :series="highFindingSeries"
        :delta="highDelta"
        delta-label="较昨日"
        polarity="risk"
        accent="danger"
        :hint="highRiskHint"
        :loading="distState === 'loading'"
        :aria-label="`高危漏洞 ${highRiskCount ?? '--'} 个，点击查看 Finding 管理`"
        @open="router.push('/findings')"
      />

      <StatCard
        class="sx-span-3"
        label="扫描任务"
        :value="stats.taskCount"
        unit="个"
        :icon="Aim"
        :series="scanSeries"
        :delta="scanDelta"
        delta-label="较昨日"
        polarity="info"
        accent="primary"
        :hint="scanHint"
        :loading="statsState === 'loading'"
        :aria-label="`扫描任务 ${stats.taskCount ?? '--'} 个，点击查看扫描任务`"
        @open="router.push('/tasks')"
      />

      <StatCard
        class="sx-span-3"
        label="资产数"
        :value="stats.assetCount"
        unit="台"
        :icon="Box"
        :series="assetSeries"
        :delta="assetDelta"
        delta-label="较本次会话"
        polarity="info"
        accent="default"
        :hint="assetHint"
        :loading="statsState === 'loading'"
        :aria-label="`资产数 ${stats.assetCount ?? '--'} 台，点击查看资产管理`"
        @open="router.push('/assets')"
      />

      <StatCard
        class="sx-span-3"
        label="风险趋势"
        :value="riskValue"
        unit="/100"
        :icon="TrendCharts"
        :series="findingSeries"
        :delta="findingDelta"
        delta-label="较昨日"
        polarity="risk"
        accent="default"
        :hint="riskHint"
        :loading="distState === 'loading'"
        :aria-label="`风险趋势指数 ${riskValue ?? '--'}，点击查看 Finding 管理`"
        @open="router.push('/findings')"
      />
    </section>

    <!-- ===================== 图表 ===================== -->
    <section class="sx-grid" aria-label="风险图表">
      <article class="sx-panel sx-span-5" aria-labelledby="sx-dist-title">
        <div class="sx-panel__head">
          <div>
            <h2 id="sx-dist-title" class="sx-panel__title">风险分布</h2>
            <p class="sx-panel__meta">按漏洞等级统计</p>
          </div>
          <span class="sx-panel__stat">
            <template v-if="distState === 'ready' || distState === 'empty'">
              共 <strong>{{ formatNumber(distTotal) }}</strong> 个
            </template>
            <template v-else>—</template>
          </span>
        </div>
        <div class="sx-panel__body">
          <SeverityDonut
            :items="severityItems"
            :total="distTotal"
            :state="distState"
            :aria-label="donutAria"
            @retry="fetchDistribution"
            @action="router.push('/tasks')"
          />
        </div>
      </article>

      <article class="sx-panel sx-span-7" aria-labelledby="sx-trend-title">
        <div class="sx-panel__head">
          <div>
            <h2 id="sx-trend-title" class="sx-panel__title">近 7 天扫描 / 发现趋势</h2>
            <p class="sx-panel__meta">{{ trendMeta }}</p>
          </div>
          <ul class="sx-legend" aria-hidden="true">
            <li v-for="item in trendSeries" :key="item.name">
              <i :style="{ background: item.color }"></i>{{ item.name }}
            </li>
          </ul>
        </div>
        <div class="sx-panel__body">
          <TrendChart
            :dates="trendDates"
            :series="trendSeries"
            :state="trendState"
            :aria-label="trendAria"
            @retry="retryTrend"
            @action="router.push('/tasks')"
          />
        </div>
      </article>
    </section>

    <!-- ===================== 最近任务 + 最新发现 ===================== -->
    <section class="sx-grid" aria-label="任务与发现">
      <article class="sx-panel sx-span-7" aria-labelledby="sx-tasks-title">
        <div class="sx-panel__head">
          <div>
            <h2 id="sx-tasks-title" class="sx-panel__title">最近任务</h2>
            <p class="sx-panel__meta">最新创建的扫描任务</p>
          </div>
          <button type="button" class="sx-link" @click="router.push('/tasks')">
            全部任务
            <el-icon :size="12" aria-hidden="true"><ArrowRight /></el-icon>
          </button>
        </div>

        <div class="sx-panel__body sx-panel__body--flush sx-table-wrap">
          <div
            v-if="taskState === 'loading'"
            class="sx-table-skeleton"
            role="status"
            aria-label="最近任务加载中"
          >
            <div class="sx-table-skeleton__head" aria-hidden="true">
              <span class="sx-skel"></span>
              <span class="sx-skel"></span>
              <span class="sx-skel"></span>
              <span class="sx-skel"></span>
              <span class="sx-skel"></span>
              <span class="sx-skel"></span>
            </div>
            <div v-for="row in 5" :key="row" class="sx-table-skeleton__row" aria-hidden="true">
              <span class="sx-skel"></span>
              <span class="sx-skel"></span>
              <span class="sx-skel"></span>
              <span class="sx-skel"></span>
              <span class="sx-skel"></span>
              <span class="sx-skel"></span>
            </div>
          </div>

          <div v-else-if="taskState === 'error'" class="sx-state sx-state--inline" role="alert">
            <span class="sx-state__icon" aria-hidden="true">
              <el-icon :size="16"><Warning /></el-icon>
            </span>
            <p class="sx-state__title">最近任务加载失败</p>
            <p class="sx-state__sub">接口暂时不可用，请稍后重试</p>
            <el-button size="small" @click="fetchRecentTasks">重试</el-button>
          </div>

          <div v-else-if="recentTasks.length === 0" class="sx-state sx-state--inline">
            <span class="sx-state__icon" aria-hidden="true">
              <el-icon :size="16"><Aim /></el-icon>
            </span>
            <p class="sx-state__title">暂无扫描任务</p>
            <p class="sx-state__sub">创建第一个扫描任务，开始收敛资产暴露面</p>
            <el-button size="small" type="primary" @click="router.push('/tasks')">新建扫描任务</el-button>
          </div>

          <el-table v-else :data="recentTasks" size="small" class="sx-table">
            <el-table-column prop="id" label="ID" width="64">
              <template #default="{ row }">
                <span class="sx-cell-muted">{{ row.id }}</span>
              </template>
            </el-table-column>
            <el-table-column label="任务名称" min-width="170" show-overflow-tooltip>
              <template #default="{ row }">
                <span class="sx-cell-strong">{{ row.taskName || '未命名任务' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="目标" min-width="140" show-overflow-tooltip>
              <template #default="{ row }">{{ row.target || '—' }}</template>
            </el-table-column>
            <el-table-column label="类型" width="104" show-overflow-tooltip>
              <template #default="{ row }">{{ scanTypeText(row.scanType) }}</template>
            </el-table-column>
            <el-table-column label="状态" width="96">
              <template #default="{ row }">
                <span class="sx-status" :class="statusClass(row.status)">
                  <i class="sx-status__dot" aria-hidden="true"></i>
                  {{ statusText(row.status) }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="创建时间" width="146">
              <template #default="{ row }">
                <span class="sx-cell-muted">{{ formatDateTime(row.createTime) }}</span>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </article>

      <article class="sx-panel sx-span-5" aria-labelledby="sx-findings-title">
        <div class="sx-panel__head">
          <div>
            <h2 id="sx-findings-title" class="sx-panel__title">最新高危发现</h2>
            <p class="sx-panel__meta">严重 / 高危级别漏洞</p>
          </div>
          <button type="button" class="sx-link" @click="router.push('/findings')">
            全部发现
            <el-icon :size="12" aria-hidden="true"><ArrowRight /></el-icon>
          </button>
        </div>

        <div class="sx-panel__body sx-panel__body--flush">
          <div
            v-if="findingsState === 'loading'"
            class="sx-list-skeleton"
            role="status"
            aria-label="高危发现加载中"
          >
            <div v-for="row in 4" :key="row" class="sx-list-skeleton__row" aria-hidden="true">
              <span class="sx-skel"></span>
              <span class="sx-skel"></span>
            </div>
          </div>

          <div v-else-if="findingsState === 'error'" class="sx-state sx-state--inline" role="alert">
            <span class="sx-state__icon" aria-hidden="true">
              <el-icon :size="16"><Warning /></el-icon>
            </span>
            <p class="sx-state__title">高危发现加载失败</p>
            <p class="sx-state__sub">接口暂时不可用，请稍后重试</p>
            <el-button size="small" @click="fetchVulns">重试</el-button>
          </div>

          <div v-else-if="highFindings.length === 0" class="sx-state sx-state--inline">
            <span class="sx-state__icon" aria-hidden="true">
              <el-icon :size="16"><Warning /></el-icon>
            </span>
            <p class="sx-state__title">{{ findingsEmptyTitle }}</p>
            <p class="sx-state__sub">{{ findingsEmptySub }}</p>
            <el-button size="small" type="primary" @click="router.push('/tasks')">去创建扫描任务</el-button>
          </div>

          <ul v-else class="sx-findings" aria-label="最新高危发现列表">
            <li v-for="item in highFindings" :key="item.id">
              <button
                type="button"
                class="sx-finding"
                :aria-label="`查看高危发现：${item.vulnName || '未命名漏洞'}`"
                @click="router.push('/findings')"
              >
                <span class="sx-sev" :class="severityClass(item.level)">{{ item.level }}</span>
                <span class="sx-finding__main">
                  <span class="sx-finding__title">{{ item.vulnName || '未命名漏洞' }}</span>
                  <span class="sx-finding__meta">
                    <span>{{ item.assetId ? `资产 #${item.assetId}` : '未关联资产' }}</span>
                    <span aria-hidden="true">·</span>
                    <span>{{ formatDateTime(item.createTime) }}</span>
                  </span>
                </span>
                <el-icon class="sx-finding__arrow" :size="14" aria-hidden="true">
                  <ArrowRight />
                </el-icon>
              </button>
            </li>
          </ul>
        </div>
      </article>
    </section>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  Aim,
  ArrowRight,
  Box,
  Refresh,
  TrendCharts,
  Warning,
  WarningFilled
} from '@element-plus/icons-vue'
import request from '@/utils/request'
import { useUserStore } from '@/store/user'
import StatCard from '@/components/StatCard.vue'
import SeverityDonut from '@/components/SeverityDonut.vue'
import TrendChart from '@/components/TrendChart.vue'

// 统计卡片 10s 刷新；图表/列表类数据量较大，60s 刷新一次（同时降低接口压力）
const STATS_POLL_INTERVAL = 10000
const BOARD_POLL_INTERVAL = 60000
const TREND_DAYS = 7
// 现有接口没有「按天聚合」能力，用最近 50 条记录在前端聚合 7 天趋势
const LIST_LIMIT = 50
const RECENT_TASK_LIMIT = 5
const RECENT_FINDING_LIMIT = 5

const HIGH_LEVELS = ['严重', '高危']
const RISK_WEIGHTS = { 严重: 100, 高危: 75, 中危: 50, 低危: 25, 信息: 5 }
const SEVERITY_META = [
  { name: '严重', color: '#f87171' },
  { name: '高危', color: '#fb923c' },
  { name: '中危', color: '#fbbf24' },
  { name: '低危', color: '#60a5fa' },
  { name: '信息', color: '#64748b' }
]

const router = useRouter()
const userStore = useUserStore()

const stats = ref({})
const distribution = ref({})
const tasks = ref([])
const vulns = ref([])
const loginPoints = ref([])

// 分区块状态：loading | ready | empty | error
const statsState = ref('loading')
const distState = ref('loading')
const taskState = ref('loading')
const vulnState = ref('loading')
const loginState = ref('loading')

const lastUpdated = ref(null)
const refreshing = ref(false)
const isPageVisible = ref(document.visibilityState === 'visible')
const sessionBaseline = ref(null)

let statsTimer = null
let boardTimer = null
let statsInFlight = false
let boardInFlight = false
let disposed = false

const countFormatter = new Intl.NumberFormat('zh-CN')

const displayName = computed(() => userStore.username || '安全运营人员')
const canViewVulns = computed(() => userStore.hasPermission('vuln:list'))

const lastUpdatedText = computed(() => {
  if (!lastUpdated.value) return ''
  return lastUpdated.value.toLocaleTimeString('zh-CN', { hour12: false })
})

/* ---------------- 日期与序列 ---------------- */
function pad2(value) {
  return String(value).padStart(2, '0')
}

function buildLastDates(days) {
  const dates = []
  const now = new Date()
  for (let i = days - 1; i >= 0; i--) {
    const day = new Date(now.getFullYear(), now.getMonth(), now.getDate())
    day.setDate(day.getDate() - i)
    const key = `${day.getFullYear()}-${pad2(day.getMonth() + 1)}-${pad2(day.getDate())}`
    dates.push({ key, label: `${pad2(day.getMonth() + 1)}-${pad2(day.getDate())}` })
  }
  return dates
}

// 后端 LocalDateTime 序列化为 ISO（2026-10-30T12:00:00）或空格分隔均可兼容
function dayKeyOf(value) {
  if (!value) return ''
  return String(value).slice(0, 10)
}

function countByDay(items) {
  const map = new Map()
  for (const item of items || []) {
    const key = dayKeyOf(item.createTime)
    if (!key) continue
    map.set(key, (map.get(key) || 0) + 1)
  }
  return map
}

const trendDays = computed(() => buildLastDates(TREND_DAYS))
const trendDates = computed(() => trendDays.value.map((day) => day.label))

const taskDayCounts = computed(() => countByDay(tasks.value))
const vulnDayCounts = computed(() => countByDay(vulns.value))
const highVulnDayCounts = computed(() =>
  countByDay(vulns.value.filter((item) => HIGH_LEVELS.includes(item.level)))
)

const scanSeries = computed(() => trendDays.value.map((day) => taskDayCounts.value.get(day.key) || 0))
const findingSeries = computed(() => trendDays.value.map((day) => vulnDayCounts.value.get(day.key) || 0))
const highFindingSeries = computed(() =>
  trendDays.value.map((day) => highVulnDayCounts.value.get(day.key) || 0)
)
const loginSeries = computed(() => {
  const map = new Map()
  for (const point of loginPoints.value) {
    const key = dayKeyOf(point.date)
    if (key) map.set(key, Number(point.count) || 0)
  }
  return trendDays.value.map((day) => map.get(day.key) || 0)
})

// 资产卡暂无历史时序数据，用会话内快照对比保证“趋势箭头”语义诚实
const assetSeries = computed(() => [])

/* ---------------- 风险分布与 KPI ---------------- */
const distTotal = computed(() =>
  SEVERITY_META.reduce((sum, item) => sum + (Number(distribution.value[item.name]) || 0), 0)
)

const severityItems = computed(() =>
  SEVERITY_META.map((item) => {
    const value = Number(distribution.value[item.name]) || 0
    return {
      name: item.name,
      color: item.color,
      value,
      percent: distTotal.value ? Math.round((value / distTotal.value) * 100) : 0
    }
  })
)

const highRiskCount = computed(() => {
  if (distState.value === 'loading' || distState.value === 'error') {
    const fallback = stats.value.highRiskVulnCount
    return fallback === undefined || fallback === null ? null : Number(fallback)
  }
  return SEVERITY_META.filter((item) => HIGH_LEVELS.includes(item.name)).reduce(
    (sum, item) => sum + (Number(distribution.value[item.name]) || 0),
    0
  )
})

const riskIndex = computed(() => {
  if (distTotal.value === 0) return 0
  const score = SEVERITY_META.reduce(
    (sum, item) => sum + (RISK_WEIGHTS[item.name] || 0) * (Number(distribution.value[item.name]) || 0),
    0
  )
  return Math.round(score / distTotal.value)
})

const riskValue = computed(() =>
  distState.value === 'loading' || distState.value === 'error' ? null : riskIndex.value
)

const vulnTotal = computed(() => {
  const fromStats = Number(stats.value.vulnCount)
  return Number.isFinite(fromStats) ? fromStats : distTotal.value
})

function deltaOf(series) {
  if (!Array.isArray(series) || series.length < 2) return null
  return series[series.length - 1] - series[series.length - 2]
}

const scanDelta = computed(() => (taskState.value === 'ready' ? deltaOf(scanSeries.value) : null))
const findingDelta = computed(() => (vulnState.value === 'ready' ? deltaOf(findingSeries.value) : null))
const highDelta = computed(() => (vulnState.value === 'ready' ? deltaOf(highFindingSeries.value) : null))
const assetDelta = computed(() => {
  const base = sessionBaseline.value
  if (!base || base.assetCount === undefined || base.assetCount === null) return null
  return (Number(stats.value.assetCount) || 0) - (Number(base.assetCount) || 0)
})

const highRiskHint = computed(() => {
  if (highRiskCount.value === null) return '等级分布接口不可用'
  if (!vulnTotal.value) return '暂无漏洞记录'
  const percent = Math.round((Number(highRiskCount.value) / vulnTotal.value) * 100)
  return `占全部漏洞 ${percent}%`
})

const scanHint = computed(() => {
  const total = scanSeries.value.reduce((sum, value) => sum + value, 0)
  const running = tasks.value.filter((item) => item.status === 'RUNNING').length
  return `近 7 天 ${total} 个 · 执行中 ${running} 个`
})

const assetHint = computed(() => '已纳管资产总数')
const riskHint = computed(() => {
  const today = Number(stats.value.todayNewVulnCount)
  if (!Number.isFinite(today)) return '综合严重度评分 · 0–100'
  return `今日新增 ${today} 个 · 综合严重度`
})

/* ---------------- 图表序列 ---------------- */
const trendSeries = computed(() => {
  const series = [
    { name: '扫描任务', color: '#4f8cf7', data: scanSeries.value, area: true }
  ]
  if (canViewVulns.value) {
    series.push({ name: '新增发现', color: '#f87171', data: findingSeries.value, area: true })
  }
  if (loginSeries.value.some((value) => value > 0)) {
    series.push({ name: '登录活动', color: '#64748b', data: loginSeries.value, dashed: true, area: false })
  }
  return series
})

const trendState = computed(() => {
  if (taskState.value === 'loading' || vulnState.value === 'loading') return 'loading'
  const hasData = trendSeries.value.some((item) => item.data.some((value) => value > 0))
  if (hasData) return 'ready'
  const sources = [taskState.value, vulnState.value, loginState.value]
  if (sources.every((state) => state === 'error')) return 'error'
  if (taskState.value === 'error' || vulnState.value === 'error') return 'error'
  return 'empty'
})

const trendMeta = computed(() =>
  canViewVulns.value
    ? '扫描任务创建量与新增漏洞发现'
    : '扫描任务创建量（当前账号无漏洞查看权限）'
)

const donutAria = computed(() => {
  const parts = severityItems.value
    .filter((item) => item.value > 0)
    .map((item) => `${item.name} ${item.value} 个`)
  return `风险分布环形图：共 ${distTotal.value} 个漏洞${parts.length ? `，${parts.join('，')}` : ''}`
})

const trendAria = computed(() => {
  const summary = trendSeries.value
    .map(
      (item) =>
        `${item.name}近 7 天共 ${item.data.reduce((sum, value) => sum + value, 0)} ${
          item.name === '登录活动' ? '次' : '个'
        }`
    )
    .join('，')
  return `近 7 天扫描与发现趋势折线图：${summary}`
})

/* ---------------- 列表 ---------------- */
const recentTasks = computed(() => tasks.value.slice(0, RECENT_TASK_LIMIT))

const highFindings = computed(() =>
  vulns.value
    .filter((item) => HIGH_LEVELS.includes(item.level))
    .slice()
    .sort((a, b) => String(b.createTime || '').localeCompare(String(a.createTime || '')))
    .slice(0, RECENT_FINDING_LIMIT)
)

const findingsState = computed(() => {
  if (!canViewVulns.value) return 'empty'
  if (vulnState.value === 'loading') return 'loading'
  if (vulnState.value === 'error') return 'error'
  return highFindings.value.length ? 'ready' : 'empty'
})

const findingsEmptyTitle = computed(() =>
  canViewVulns.value ? '暂无高危发现' : '当前账号无漏洞查看权限'
)

const findingsEmptySub = computed(() =>
  canViewVulns.value
    ? '最近没有严重或高危级别的漏洞记录'
    : '请联系管理员开通「漏洞查看」权限后再查看'
)

/* ---------------- 格式化 ---------------- */
function formatNumber(value) {
  const num = Number(value)
  return Number.isFinite(num) ? countFormatter.format(num) : '--'
}

function formatDateTime(value) {
  if (!value) return '--'
  const str = String(value).replace('T', ' ')
  return str.length >= 16 ? str.slice(0, 16) : str
}

function scanTypeText(type) {
  const map = {
    port_scan: '端口扫描',
    subdomain_scan: '子域名扫描',
    web_fingerprint: 'Web 指纹',
    dir_scan: '目录扫描',
    sql_injection: 'SQL 注入',
    xss: 'XSS',
    unauthorized_access: '未授权访问'
  }
  return map[type] || type || '—'
}

function statusText(status) {
  const map = { WAITING: '等待中', RUNNING: '执行中', FINISHED: '已完成', FAILED: '失败', STOPPED: '已停止' }
  return map[status] || status || '—'
}

function statusClass(status) {
  const map = {
    WAITING: 'is-waiting',
    RUNNING: 'is-running',
    FINISHED: 'is-finished',
    FAILED: 'is-failed',
    STOPPED: 'is-stopped'
  }
  return map[status] || 'is-stopped'
}

function severityClass(level) {
  const map = {
    严重: 'is-critical',
    高危: 'is-high',
    中危: 'is-medium',
    低危: 'is-low',
    信息: 'is-info'
  }
  return map[level] || 'is-info'
}

/* ---------------- 数据获取 ---------------- */
async function fetchStats() {
  try {
    const res = await request.get('/dashboard/stats')
    if (res.code === 200) {
      const next = res.data || {}
      if (!sessionBaseline.value && next.assetCount !== undefined) {
        sessionBaseline.value = { ...next }
      }
      stats.value = next
      statsState.value = 'ready'
    } else {
      statsState.value = 'error'
    }
  } catch (e) {
    statsState.value = 'error'
  }
}

async function fetchDistribution() {
  try {
    const res = await request.get('/dashboard/vuln-distribution')
    if (res.code === 200) {
      distribution.value = res.data || {}
      const total = Object.values(distribution.value).reduce(
        (sum, value) => sum + (Number(value) || 0),
        0
      )
      distState.value = total === 0 ? 'empty' : 'ready'
    } else {
      distState.value = 'error'
    }
  } catch (e) {
    distState.value = 'error'
  }
}

async function fetchRecentTasks() {
  try {
    const res = await request.get('/scan-tasks', { params: { pageNum: 1, pageSize: LIST_LIMIT } })
    if (res.code === 200) {
      tasks.value = res.data?.records || []
      taskState.value = 'ready'
    } else {
      taskState.value = 'error'
    }
  } catch (e) {
    taskState.value = 'error'
  }
}

async function fetchVulns() {
  // 漏洞列表接口需要 vuln:list 权限，无权限时不发请求，直接展示引导空态
  if (!canViewVulns.value) {
    vulns.value = []
    vulnState.value = 'ready'
    return
  }
  try {
    const res = await request.get('/vulns', { params: { pageNum: 1, pageSize: LIST_LIMIT } })
    if (res.code === 200) {
      vulns.value = res.data?.records || []
      vulnState.value = 'ready'
    } else {
      vulnState.value = 'error'
    }
  } catch (e) {
    vulnState.value = 'error'
  }
}

async function fetchLoginTrend() {
  try {
    const res = await request.get('/dashboard/login-trend', { params: { days: TREND_DAYS } })
    if (res.code === 200) {
      loginPoints.value = Array.isArray(res.data) ? res.data : []
      loginState.value = 'ready'
    } else {
      loginState.value = 'error'
    }
  } catch (e) {
    loginState.value = 'error'
  }
}

/* ---------------- 刷新与轮询 ---------------- */
async function refreshStatsQuietly() {
  if (statsInFlight) return
  statsInFlight = true
  try {
    await fetchStats()
    lastUpdated.value = new Date()
  } finally {
    statsInFlight = false
  }
}

async function refreshBoard() {
  if (boardInFlight) return
  boardInFlight = true
  try {
    await Promise.allSettled([
      fetchDistribution(),
      fetchRecentTasks(),
      fetchVulns(),
      fetchLoginTrend()
    ])
    lastUpdated.value = new Date()
  } finally {
    boardInFlight = false
  }
}

async function refreshAll() {
  if (refreshing.value) return
  refreshing.value = true
  try {
    await Promise.allSettled([
      fetchStats(),
      fetchDistribution(),
      fetchRecentTasks(),
      fetchVulns(),
      fetchLoginTrend()
    ])
    lastUpdated.value = new Date()
  } finally {
    refreshing.value = false
  }
}

async function retryStats() {
  await fetchStats()
  lastUpdated.value = new Date()
}

async function retryTrend() {
  await Promise.allSettled([fetchRecentTasks(), fetchVulns(), fetchLoginTrend()])
  lastUpdated.value = new Date()
}

function startPolling() {
  stopPolling()
  if (!isPageVisible.value) return
  statsTimer = setInterval(refreshStatsQuietly, STATS_POLL_INTERVAL)
  boardTimer = setInterval(refreshBoard, BOARD_POLL_INTERVAL)
}

function stopPolling() {
  if (statsTimer) {
    clearInterval(statsTimer)
    statsTimer = null
  }
  if (boardTimer) {
    clearInterval(boardTimer)
    boardTimer = null
  }
}

function handleVisibilityChange() {
  isPageVisible.value = document.visibilityState === 'visible'
  if (isPageVisible.value) {
    refreshAll()
    startPolling()
  } else {
    stopPolling()
  }
}

onMounted(async () => {
  await refreshAll()
  // 首次请求期间可能已切走页面，避免在卸载后启动定时器/绑定监听
  if (disposed) return
  startPolling()
  document.addEventListener('visibilitychange', handleVisibilityChange)
})

onBeforeUnmount(() => {
  disposed = true
  stopPolling()
  document.removeEventListener('visibilitychange', handleVisibilityChange)
})
</script>
