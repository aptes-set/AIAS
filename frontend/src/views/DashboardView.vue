<template>
  <div class="dashboard">
    <!-- 顶部欢迎语 -->
    <el-card shadow="never" class="welcome-card">
      <div class="welcome-header">
        <div>
          <h2>欢迎使用 Sentinel-X 安全运营平台</h2>
          <p>当前登录用户：{{ userStore.username || '未登录' }}</p>
        </div>
        <div class="refresh-area">
          <span class="last-updated">
            <template v-if="lastUpdatedText">最后更新：{{ lastUpdatedText }}</template>
            <template v-else-if="!isPageVisible">已暂停刷新（页面不可见）</template>
          </span>
          <el-button size="small" :loading="refreshing" @click="refreshAll(true)">
            <el-icon v-if="!refreshing"><Refresh /></el-icon>&nbsp;刷新
          </el-button>
        </div>
      </div>
    </el-card>

    <!-- 统计卡片 -->
    <el-row :gutter="16" class="stat-row">
      <el-col :xs="12" :sm="12" :md="6">
        <el-card shadow="hover" class="clickable stat-card stat-card--blue" @click="$router.push('/assets')">
          <div class="stat-item">
            <div class="stat-value">{{ formatStatValue(stats.assetCount) }}</div>
            <div class="stat-label">资产总数</div>
          </div>
        </el-card>
      </el-col>
      <el-col :xs="12" :sm="12" :md="6">
        <el-card shadow="hover" class="clickable stat-card stat-card--cyan" @click="$router.push('/tasks')">
          <div class="stat-item">
            <div class="stat-value">{{ formatStatValue(stats.taskCount) }}</div>
            <div class="stat-label">扫描任务</div>
          </div>
        </el-card>
      </el-col>
      <el-col :xs="12" :sm="12" :md="6">
        <el-card shadow="hover" class="clickable stat-card stat-card--purple" @click="$router.push('/vulns')">
          <div class="stat-item">
            <div class="stat-value">{{ formatStatValue(stats.vulnCount) }}</div>
            <div class="stat-label">漏洞总数</div>
          </div>
        </el-card>
      </el-col>
      <el-col :xs="12" :sm="12" :md="6">
        <el-card shadow="hover" class="clickable stat-card stat-card--green" @click="$router.push('/reports')">
          <div class="stat-item">
            <div class="stat-value">{{ formatStatValue(stats.todayNewVulnCount) }}</div>
            <div class="stat-label">今日新增漏洞</div>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <!-- 图表区域 -->
    <el-row :gutter="16" class="chart-row">
      <el-col :xs="24" :md="14">
        <el-card shadow="never">
          <template #header>登录趋势</template>
          <div class="chart-body">
            <div ref="loginTrendRef" class="chart-canvas"></div>
            <div v-if="loginTrendState === 'loading'" class="chart-mask">
              <span class="chart-spinner"></span>
              <span>加载中…</span>
            </div>
            <div v-else-if="loginTrendState === 'empty'" class="chart-mask chart-empty">
              <el-icon :size="32"><DataLine /></el-icon>
              <p>暂无登录数据</p>
            </div>
          </div>
        </el-card>
      </el-col>
      <el-col :xs="24" :md="10">
        <el-card shadow="never">
          <template #header>漏洞等级分布</template>
          <div class="chart-body">
            <div ref="vulnDistRef" class="chart-canvas"></div>
            <div v-if="vulnDistState === 'loading'" class="chart-mask">
              <span class="chart-spinner"></span>
              <span>加载中…</span>
            </div>
            <div v-else-if="vulnDistState === 'empty'" class="chart-mask chart-empty">
              <el-icon :size="32"><PieChart /></el-icon>
              <p>暂无漏洞数据</p>
            </div>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <!-- 最近任务 -->
    <el-row :gutter="16" class="chart-row">
      <el-col :span="24">
        <el-card shadow="never">
          <template #header>最近扫描任务</template>
          <el-table :data="recentTasks" border stripe empty-text="暂无任务">
            <el-table-column prop="id" label="ID" width="80" />
            <el-table-column prop="taskName" label="任务名称" min-width="160" show-overflow-tooltip />
            <el-table-column prop="target" label="目标" min-width="140" show-overflow-tooltip />
            <el-table-column prop="scanType" label="类型" width="120">
              <template #default="{ row }">{{ scanTypeText(row.scanType) }}</template>
            </el-table-column>
            <el-table-column prop="status" label="状态" width="100">
              <template #default="{ row }">
                <el-tag :type="statusTagType(row.status)">{{ statusText(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="createTime" label="创建时间" width="180" />
          </el-table>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onBeforeUnmount, nextTick } from 'vue'
import * as echarts from 'echarts'
import { Refresh, DataLine, PieChart } from '@element-plus/icons-vue'
import request from '@/utils/request'
import { useUserStore } from '@/store/user'

// 轮询周期：统计卡片变化最频繁，10s 准实时刷新；
// 图表和最近任务变化较慢，30s 刷新即可
const STATS_POLL_INTERVAL = 10000
const CHART_POLL_INTERVAL = 30000

const userStore = useUserStore()
const stats = ref({})
const recentTasks = ref([])
const loginTrendRef = ref(null)
const vulnDistRef = ref(null)
const lastUpdated = ref(null)
const refreshing = ref(false)
const isPageVisible = ref(document.visibilityState === 'visible')
let loginTrendChart = null
let vulnDistChart = null

// 统一图表主题：主色与统计卡片一致，坐标轴/网格样式两张图表共用
// （仅调整颜色常量以适配暗色主题，不改任何逻辑）
const THEME_COLOR = '#4f8cf7'
const AXIS_LABEL_STYLE = { fontSize: 12, color: '#94a3b8' }
const SPLIT_LINE_STYLE = { lineStyle: { type: 'dashed', color: 'rgba(255, 255, 255, 0.06)' } }
// 漏洞等级 → 语义色（严重/高危/中危/低危/信息），与全局状态色保持统一
const VULN_COLORS = ['#f87171', '#fbbf24', '#4f8cf7', '#94a3b8', '#34d399']
// 图表展示状态：loading（首次加载中）/ empty（无数据）/ ready
const loginTrendState = ref('loading')
const vulnDistState = ref('loading')

// 数值格式化：空值统一显示“--”，卡片与提示框使用千分位，坐标轴超过 1 万以“万”显示
const countFormatter = new Intl.NumberFormat('zh-CN')
function formatStatValue(value) {
  if (value === null || value === undefined || value === '') return '--'
  const num = Number(value)
  return Number.isFinite(num) ? countFormatter.format(num) : '--'
}
function formatAxisCount(value) {
  if (value >= 10000) return `${(value / 10000).toFixed(1).replace(/\.0$/, '')}万`
  return countFormatter.format(value)
}

let statsTimer = null
let chartTimer = null
let statsInFlight = false
let chartInFlight = false

const lastUpdatedText = computed(() => {
  if (!lastUpdated.value) return ''
  return lastUpdated.value.toLocaleTimeString('zh-CN', { hour12: false })
})

onMounted(async () => {
  await nextTick()
  await refreshAll()

  startPolling()

  // 页面不可见时暂停轮询，回到前台立即刷新一次再恢复，避免后台标签页空耗请求
  document.addEventListener('visibilitychange', handleVisibilityChange)
  window.addEventListener('resize', handleResize)
})

onBeforeUnmount(() => {
  stopPolling()
  document.removeEventListener('visibilitychange', handleVisibilityChange)
  window.removeEventListener('resize', handleResize)
  if (loginTrendChart) { loginTrendChart.dispose(); loginTrendChart = null }
  if (vulnDistChart) { vulnDistChart.dispose(); vulnDistChart = null }
})

function startPolling() {
  stopPolling()
  if (!isPageVisible.value) return
  statsTimer = setInterval(fetchStatsQuietly, STATS_POLL_INTERVAL)
  chartTimer = setInterval(refreshChartsAndTasks, CHART_POLL_INTERVAL)
}

function stopPolling() {
  if (statsTimer) { clearInterval(statsTimer); statsTimer = null }
  if (chartTimer) { clearInterval(chartTimer); chartTimer = null }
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

async function refreshAll(manual = false) {
  if (refreshing.value) return
  refreshing.value = true
  try {
    await Promise.all([
      fetchStats(),
      refreshChartsAndTasks()
    ])
    lastUpdated.value = new Date()
  } finally {
    refreshing.value = false
  }
}

// 静默刷新统计卡片：防止上一次请求未完成时再次发起，避免请求堆积
async function fetchStatsQuietly() {
  if (statsInFlight) return
  statsInFlight = true
  try {
    await fetchStats()
    lastUpdated.value = new Date()
  } finally {
    statsInFlight = false
  }
}

async function refreshChartsAndTasks() {
  if (chartInFlight) return
  chartInFlight = true
  try {
    await Promise.all([
      fetchLoginTrend(),
      fetchVulnDistribution(),
      fetchRecentTasks()
    ])
  } finally {
    chartInFlight = false
  }
}

async function fetchStats() {
  try {
    const res = await request.get('/dashboard/stats')
    if (res.code === 200) {
      stats.value = res.data || {}
    }
  } catch (e) { /* 接口未就绪时保持占位 */ }
}

async function fetchLoginTrend() {
  try {
    const res = await request.get('/dashboard/login-trend', { params: { days: 7 } })
    if (res.code === 200 && loginTrendRef.value) {
      const data = res.data || []
      renderLoginTrend(data)
    } else {
      loginTrendState.value = 'empty'
    }
  } catch (e) {
    loginTrendState.value = 'empty'
  }
}

async function fetchVulnDistribution() {
  try {
    const res = await request.get('/dashboard/vuln-distribution')
    if (res.code === 200 && vulnDistRef.value) {
      const data = res.data || {}
      renderVulnDist(data)
    } else {
      vulnDistState.value = 'empty'
    }
  } catch (e) {
    vulnDistState.value = 'empty'
  }
}

async function fetchRecentTasks() {
  try {
    const res = await request.get('/scan-tasks', { params: { pageNum: 1, pageSize: 5 } })
    if (res.code === 200) {
      recentTasks.value = res.data.records || []
    }
  } catch (e) { /* 占位 */ }
}

// 图表只 init 一次，之后通过 setOption 增量更新，避免每次轮询都重建实例
function ensureChart(chartRef, existing) {
  if (existing && !existing.isDisposed()) return existing
  if (!chartRef.value) return null
  return echarts.init(chartRef.value)
}

// 后端按“有登录记录的日期”分组返回，无登录的日期会缺失，
// 导致 x 轴在最后一次登录日截断；这里按最近 7 天补齐日期轴，缺失日期计 0
function buildLoginTrendSeries(data, days) {
  const countByDate = new Map(data.map(item => [item.date, Number(item.count) || 0]))
  const dates = []
  const counts = []
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date()
    d.setDate(d.getDate() - i)
    const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    dates.push(key)
    counts.push(countByDate.get(key) ?? 0)
  }
  return { dates, counts }
}

function renderLoginTrend(data) {
  loginTrendChart = ensureChart(loginTrendRef, loginTrendChart)
  if (!loginTrendChart) return
  const { dates, counts } = buildLoginTrendSeries(Array.isArray(data) ? data : [], 7)
  loginTrendState.value = 'ready'
  loginTrendChart.setOption({
    color: [THEME_COLOR],
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'line', lineStyle: { color: '#475569' } },
      valueFormatter: (value) => `${countFormatter.format(value ?? 0)} 次`
    },
    grid: { left: 16, right: 24, top: 32, bottom: 8, containLabel: true },
    xAxis: {
      type: 'category',
      data: dates,
      boundaryGap: false,
      axisLine: { lineStyle: { color: 'rgba(255, 255, 255, 0.12)' } },
      axisTick: { show: false },
      axisLabel: { ...AXIS_LABEL_STYLE, formatter: (value) => value.slice(5) }
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      axisLabel: { ...AXIS_LABEL_STYLE, formatter: formatAxisCount },
      splitLine: SPLIT_LINE_STYLE
    },
    series: [{
      data: counts,
      type: 'line',
      smooth: true,
      symbol: 'circle',
      symbolSize: 6,
      showSymbol: false,
      lineStyle: { width: 2 },
      areaStyle: {
        color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          { offset: 0, color: 'rgba(79, 140, 247, 0.25)' },
          { offset: 1, color: 'rgba(79, 140, 247, 0.02)' }
        ])
      }
    }]
  })
}

function renderVulnDist(data) {
  vulnDistChart = ensureChart(vulnDistRef, vulnDistChart)
  if (!vulnDistChart) return
  const levels = ['严重', '高危', '中危', '低危', '信息']
  const total = levels.reduce((sum, level) => sum + (Number(data[level]) || 0), 0)
  vulnDistState.value = total === 0 ? 'empty' : 'ready'
  if (total === 0) {
    vulnDistChart.clear()
    return
  }
  vulnDistChart.setOption({
    tooltip: { trigger: 'item', formatter: '{b}：{c}（{d}%）' },
    legend: {
      bottom: 0,
      left: 'center',
      itemWidth: 12,
      itemHeight: 12,
      itemGap: 16,
      textStyle: AXIS_LABEL_STYLE
    },
    series: [{
      type: 'pie',
      radius: ['42%', '66%'],
      center: ['50%', '44%'],
      // 数量为 0 的等级不参与扇区渲染，避免空扇区标签在圆心处重叠
      data: levels
        .map((level, index) => ({
          name: level,
          value: Number(data[level]) || 0,
          itemStyle: { color: VULN_COLORS[index] }
        }))
        .filter(item => item.value > 0),
      itemStyle: { borderColor: '#0b0f1a', borderWidth: 2, borderRadius: 4 },
      label: { fontSize: 12, color: '#94a3b8' },
      labelLine: { length: 12, length2: 8, lineStyle: { color: '#475569' } },
      emphasis: { itemStyle: { shadowBlur: 12, shadowOffsetX: 0, shadowColor: 'rgba(0, 0, 0, 0.5)' } }
    }]
  })
}

function handleResize() {
  if (loginTrendChart && !loginTrendChart.isDisposed()) loginTrendChart.resize()
  if (vulnDistChart && !vulnDistChart.isDisposed()) vulnDistChart.resize()
}

function scanTypeText(type) {
  const map = {
    port_scan: '端口扫描', subdomain_scan: '子域名扫描', web_fingerprint: 'Web指纹',
    dir_scan: '目录扫描', sql_injection: 'SQL注入', xss: 'XSS', unauthorized_access: '未授权访问'
  }
  return map[type] || type
}

function statusText(status) {
  const map = { WAITING:'等待中', RUNNING:'执行中', FINISHED:'已完成', FAILED:'失败', STOPPED:'已停止' }
  return map[status] || status
}
function statusTagType(status) {
  const map = { WAITING:'info', RUNNING:'primary', FINISHED:'success', FAILED:'danger', STOPPED:'info' }
  return map[status] || 'info'
}
</script>

<style scoped>
.dashboard { padding: 16px; }
.welcome-card { margin-bottom: 16px; }
.welcome-header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
.welcome-header h2 { margin: 0 0 4px; color: #e2e8f0; }
.welcome-header p { margin: 0; color: #94a3b8; }
.refresh-area { display: flex; align-items: center; gap: 12px; }
.last-updated { font-size: 12px; color: #94a3b8; }
.stat-row { margin-bottom: 16px; }
.stat-item { text-align: center; padding: 20px 0; }
.stat-value { font-size: 32px; font-weight: bold; color: #e2e8f0; font-variant-numeric: tabular-nums; }
.stat-label { margin-top: 8px; color: #94a3b8; }
/* 统计卡片：左侧彩色发光条，颜色随卡片语义区分 */
.stat-card { position: relative; overflow: hidden; }
.stat-card::before {
  content: '';
  position: absolute;
  left: 0;
  top: 18%;
  height: 64%;
  width: 3px;
  border-radius: 0 3px 3px 0;
}
.stat-card--blue::before   { background: #4f8cf7; box-shadow: 0 0 12px rgba(79, 140, 247, 0.8); }
.stat-card--cyan::before   { background: #00d4ff; box-shadow: 0 0 12px rgba(0, 212, 255, 0.8); }
.stat-card--purple::before { background: #a78bfa; box-shadow: 0 0 12px rgba(167, 139, 250, 0.8); }
.stat-card--green::before  { background: #34d399; box-shadow: 0 0 12px rgba(52, 211, 153, 0.8); }
.stat-card--blue .stat-value   { color: #4f8cf7; text-shadow: 0 0 18px rgba(79, 140, 247, 0.45); }
.stat-card--cyan .stat-value   { color: #00d4ff; text-shadow: 0 0 18px rgba(0, 212, 255, 0.45); }
.stat-card--purple .stat-value { color: #a78bfa; text-shadow: 0 0 18px rgba(167, 139, 250, 0.45); }
.stat-card--green .stat-value  { color: #34d399; text-shadow: 0 0 18px rgba(52, 211, 153, 0.45); }
.chart-row { margin-top: 16px; }
.chart-body { position: relative; }
.chart-canvas { width: 100%; height: 300px; }
.chart-mask {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  left: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  font-size: 13px;
  color: #94a3b8;
  background: rgba(11, 15, 26, 0.75);
}
.chart-mask p { margin: 0; }
.chart-empty { background: rgba(11, 15, 26, 0.4); }
.chart-spinner {
  width: 26px;
  height: 26px;
  border: 3px solid rgba(255, 255, 255, 0.1);
  border-top-color: #4f8cf7;
  border-radius: 50%;
  animation: chart-spin 0.8s linear infinite;
}
@keyframes chart-spin {
  to { transform: rotate(360deg); }
}
.clickable { cursor: pointer; transition: all 0.2s; }
.clickable:hover { transform: translateY(-2px); box-shadow: 0 8px 32px rgba(0, 0, 0, 0.4); }
@media (max-width: 768px) {
  .dashboard { padding: 8px; }
  .stat-item { padding: 12px 0; }
  .stat-value { font-size: 24px; }
  .chart-canvas { height: 240px; }
}
</style>
