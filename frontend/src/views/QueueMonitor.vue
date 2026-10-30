<template>
  <div class="queue-monitor" v-loading="loading && !data">
    <el-card shadow="never" class="qm-header">
      <div class="qm-header__row">
        <div>
          <h3>队列监控</h3>
          <p>扫描任务队列深度、执行并发与失败重试的实时视图（5 秒刷新）</p>
        </div>
        <div class="qm-header__actions">
          <el-tag :type="data?.available ? 'success' : 'info'" effect="plain">
            MQ {{ data?.available ? '可用' : '不可用' }}
          </el-tag>
          <el-switch v-model="autoRefresh" active-text="自动刷新" @change="onToggleAuto" />
          <el-button :loading="loading" @click="load">刷新</el-button>
        </div>
      </div>
    </el-card>

    <el-alert v-if="error" type="error" :closable="false" show-icon class="qm-alert"
              :title="'队列数据加载失败：' + error" />

    <el-row :gutter="16" class="qm-row">
      <el-col :xs="12" :sm="6">
        <el-card shadow="hover" class="qm-kpi">
          <div class="qm-kpi__label">排队中</div>
          <div class="qm-kpi__value">{{ num(task.PENDING) }}</div>
          <div class="qm-kpi__hint">等待消费的任务</div>
        </el-card>
      </el-col>
      <el-col :xs="12" :sm="6">
        <el-card shadow="hover" class="qm-kpi">
          <div class="qm-kpi__label">执行中</div>
          <div class="qm-kpi__value qm-kpi__value--run">{{ num(task.RUNNING) }}</div>
          <div class="qm-kpi__hint">正在扫描的任务</div>
        </el-card>
      </el-col>
      <el-col :xs="12" :sm="6">
        <el-card shadow="hover" class="qm-kpi">
          <div class="qm-kpi__label">失败</div>
          <div class="qm-kpi__value qm-kpi__value--fail">{{ num(task.FAILED) }}</div>
          <div class="qm-kpi__hint">需要排查或重试</div>
        </el-card>
      </el-col>
      <el-col :xs="12" :sm="6">
        <el-card shadow="hover" class="qm-kpi">
          <div class="qm-kpi__label">死信队列</div>
          <div class="qm-kpi__value">{{ num(dlqDepth) }}</div>
          <div class="qm-kpi__hint">达到重试上限的消息</div>
        </el-card>
      </el-col>
    </el-row>

    <el-row :gutter="16" class="qm-row">
      <el-col :xs="24" :lg="14">
        <el-card shadow="never" class="qm-panel">
          <template #header>
            <div class="qm-panel__head">
              <span>队列深度</span>
              <span class="qm-panel__sub">scan_task_queue / scan_result_queue / scan_task_dlq</span>
            </div>
          </template>
          <div class="qm-queues">
            <div v-for="q in data?.queues || []" :key="q.name" class="qm-queue">
              <div class="qm-queue__name">{{ q.name }}</div>
              <div class="qm-queue__value">{{ q.messages === null ? '--' : q.messages }}</div>
              <el-progress
                :percentage="barPercent(q.messages)"
                :stroke-width="8"
                :show-text="false"
                :status="q.ok ? (q.messages > 0 ? 'warning' : 'success') : 'exception'"
              />
              <div class="qm-queue__hint">
                {{ q.ok ? ('消费者 ' + (q.consumers ?? '--')) : 'RabbitMQ 不可达' }}
              </div>
            </div>
          </div>
        </el-card>
      </el-col>
      <el-col :xs="24" :lg="10">
        <el-card shadow="never" class="qm-panel">
          <template #header>
            <div class="qm-panel__head">
              <span>任务状态分布</span>
              <span class="qm-panel__sub">全量任务</span>
            </div>
          </template>
          <div ref="chartRef" class="qm-chart" role="img" aria-label="任务状态分布环形图"></div>
        </el-card>
      </el-col>
    </el-row>

    <el-card shadow="never" class="qm-panel">
      <template #header>
        <div class="qm-panel__head">
          <span>运行中任务</span>
          <span class="qm-panel__sub">最多 10 条，按更新时间倒序</span>
        </div>
      </template>
      <el-table :data="data?.running || []" size="small" empty-text="当前没有运行中的任务">
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column prop="taskName" label="任务名称" min-width="160" show-overflow-tooltip />
        <el-table-column prop="target" label="目标" min-width="220" show-overflow-tooltip />
        <el-table-column label="进度" width="160">
          <template #default="{ row }">
            <el-progress :percentage="row.progress || 0" :stroke-width="6" />
          </template>
        </el-table-column>
        <el-table-column prop="updateTime" label="更新时间" width="180" />
      </el-table>
    </el-card>

    <el-card v-if="(data?.recentFailed || []).length" shadow="never" class="qm-panel">
      <template #header>
        <div class="qm-panel__head">
          <span>最近失败任务</span>
          <span class="qm-panel__sub">最近 5 条，建议排查后重跑</span>
        </div>
      </template>
      <el-table :data="data.recentFailed" size="small">
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column prop="taskName" label="任务名称" min-width="180" show-overflow-tooltip />
        <el-table-column prop="target" label="目标" min-width="240" show-overflow-tooltip />
        <el-table-column prop="updateTime" label="失败时间" width="180" />
      </el-table>
    </el-card>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, nextTick } from 'vue'
import * as echarts from 'echarts'
import request from '@/utils/request'

const data = ref(null)
const loading = ref(false)
const error = ref('')
const autoRefresh = ref(true)
const chartRef = ref(null)
let timer = null
let chart = null

const task = computed(() => data.value?.taskStats || {})
const dlqDepth = computed(() => {
  const q = (data.value?.queues || []).find((x) => x.name === 'scan_task_dlq')
  return q ? q.messages : null
})

function num(v) {
  return v === null || v === undefined || v < 0 ? '--' : v
}

function barPercent(v) {
  if (v === null || v === undefined) return 0
  return Math.min(100, Math.max(4, v * 2))
}

async function load() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    const res = await request.get('/monitor/queue')
    data.value = res.data || res
    await nextTick()
    renderChart()
  } catch (e) {
    error.value = e?.message || '网络错误'
  } finally {
    loading.value = false
  }
}

function renderChart() {
  if (!chartRef.value) return
  if (!chart) chart = echarts.init(chartRef.value)
  const t = task.value
  const items = [
    { name: '排队中', value: t.PENDING || 0, color: '#94a3b8' },
    { name: '执行中', value: t.RUNNING || 0, color: '#4f8cf7' },
    { name: '成功', value: t.SUCCESS || 0, color: '#34d399' },
    { name: '失败', value: t.FAILED || 0, color: '#f87171' },
    { name: '已停止', value: t.STOPPED || 0, color: '#fbbf24' }
  ]
  chart.setOption({
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'item',
      backgroundColor: 'rgba(15,22,35,.96)',
      borderColor: 'rgba(148,163,184,.24)',
      textStyle: { color: '#e7edf7', fontSize: 12 }
    },
    legend: {
      bottom: 0,
      textStyle: { fontSize: 12, color: '#cbd5e1' },
      inactiveColor: '#64748b'
    },
    series: [{
      type: 'pie',
      radius: ['52%', '74%'],
      center: ['50%', '44%'],
      avoidLabelOverlap: true,
      itemStyle: { borderColor: '#0f1623', borderWidth: 2 },
      label: { show: false },
      data: items.map((i) => ({ name: i.name, value: i.value, itemStyle: { color: i.color } }))
    }]
  })
  chart.resize()
}

function startTimer() {
  stopTimer()
  timer = setInterval(() => {
    if (document.visibilityState === 'visible') load()
  }, 5000)
}
function stopTimer() {
  if (timer) clearInterval(timer)
  timer = null
}
function onToggleAuto(val) {
  if (val) startTimer()
  else stopTimer()
}

function onResize() {
  chart && chart.resize()
}

onMounted(() => {
  load().then(startTimer)
  window.addEventListener('resize', onResize)
})
onBeforeUnmount(() => {
  stopTimer()
  window.removeEventListener('resize', onResize)
  if (chart) { chart.dispose(); chart = null }
})
</script>

<style scoped>
.queue-monitor { padding: 4px 2px 24px; }
.qm-header__row { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
.qm-header h3 { margin: 0 0 4px; font-size: 18px; }
.qm-header p { margin: 0; color: #6b7280; font-size: 13px; }
.qm-header__actions { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.qm-alert { margin: 12px 0; }
.qm-row { margin-top: 16px; }
.qm-kpi { border-radius: 12px; }
.qm-kpi__label { color: #6b7280; font-size: 13px; }
.qm-kpi__value { font-size: 30px; font-weight: 700; margin: 6px 0 2px; font-variant-numeric: tabular-nums; }
.qm-kpi__value--run { color: #4f8cf7; }
.qm-kpi__value--fail { color: #f87171; }
.qm-kpi__hint { color: #9ca3af; font-size: 12px; }
.qm-panel { margin-top: 16px; border-radius: 12px; }
.qm-panel__head { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.qm-panel__sub { color: #9ca3af; font-size: 12px; }
.qm-queues { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; }
.qm-queue { padding: 12px; border: 1px solid #eef0f4; border-radius: 10px; }
.qm-queue__name { font-size: 12px; color: #6b7280; word-break: break-all; }
.qm-queue__value { font-size: 28px; font-weight: 700; margin: 6px 0; font-variant-numeric: tabular-nums; }
.qm-queue__hint { font-size: 12px; color: #9ca3af; margin-top: 6px; }
.qm-chart { height: 260px; width: 100%; }
@media (max-width: 768px) {
  .qm-queues { grid-template-columns: 1fr; }
}
</style>
