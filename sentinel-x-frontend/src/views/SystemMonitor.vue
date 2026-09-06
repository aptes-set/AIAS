<template>
  <div class="system-monitor">
    <el-card shadow="never" class="monitor-header">
      <div class="monitor-header-row">
        <div>
          <h3>系统运行状态</h3>
          <p>实时采集扫描引擎心跳、消息队列与 JVM 运行指标</p>
        </div>
        <div class="header-status">
          <el-tag :type="overview?.engine?.onlineCount > 0 ? 'success' : 'danger'" effect="dark">
            {{ overview?.engine?.onlineCount > 0 ? '引擎在线' : '引擎离线' }}
          </el-tag>
          <el-tag :type="overview?.queue?.available ? 'success' : 'info'" effect="plain">
            消息队列 {{ overview?.queue?.available ? '正常' : '不可用' }}
          </el-tag>
          <el-tag :type="overview?.redis?.available ? 'success' : 'info'" effect="plain">
            Redis {{ overview?.redis?.available ? '正常' : '不可用' }}
          </el-tag>
        </div>
      </div>
    </el-card>

    <!-- 顶部指标卡片 -->
    <el-row :gutter="16" class="monitor-row">
      <el-col :span="6">
        <el-card shadow="hover">
          <div class="metric-item">
            <div class="metric-value">{{ fmt(overview?.engine?.avgCpuPercent, '%') }}</div>
            <div class="metric-label">引擎平均 CPU</div>
          </div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover">
          <div class="metric-item">
            <div class="metric-value">{{ fmt(overview?.engine?.avgMemoryPercent, '%') }}</div>
            <div class="metric-label">引擎平均内存</div>
          </div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover">
          <div class="metric-item">
            <div class="metric-value">{{ overview?.engine?.activeTasks ?? '--' }}</div>
            <div class="metric-label">引擎活跃任务数</div>
          </div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover">
          <div class="metric-item">
            <div class="metric-value">{{ overview?.engine?.onlineCount ?? '--' }}</div>
            <div class="metric-label">在线引擎数</div>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-row :gutter="16" class="monitor-row">
      <!-- 队列状态 -->
      <el-col :span="12">
        <el-card shadow="never">
          <template #header>消息队列状态</template>
          <div class="queue-list">
            <div class="queue-item">
              <span class="queue-name">任务队列 scan_task_queue</span>
              <el-progress :percentage="queuePercent('taskQueueDepth')" :stroke-width="14" :format="() => String(overview?.queue?.taskQueueDepth ?? '--')" />
            </div>
            <div class="queue-item">
              <span class="queue-name">结果队列 scan_result_queue</span>
              <el-progress :percentage="queuePercent('resultQueueDepth')" :stroke-width="14" :format="() => String(overview?.queue?.resultQueueDepth ?? '--')" />
            </div>
            <div class="queue-item">
              <span class="queue-name">死信队列 scan_task_dlq</span>
              <el-progress :percentage="queuePercent('deadLetterQueueDepth')" :stroke-width="14"
                           :format="() => String(overview?.queue?.deadLetterQueueDepth ?? '--')"
                           :status="(overview?.queue?.deadLetterQueueDepth ?? 0) > 0 ? 'exception' : undefined" />
            </div>
          </div>
          <div class="sub-metrics">
            <span>检查点键数量：{{ overview?.redis?.checkpointKeyCount ?? '--' }}</span>
            <span>幂等键数量：{{ overview?.redis?.idempotentKeyCount ?? '--' }}</span>
          </div>
        </el-card>
      </el-col>

      <!-- JVM 指标 -->
      <el-col :span="12">
        <el-card shadow="never">
          <template #header>后端 JVM 指标</template>
          <div class="queue-list">
            <div class="queue-item">
              <span class="queue-name">堆内存使用
                ({{ overview?.jvm?.heapUsedMb ?? '--' }} / {{ overview?.jvm?.heapMaxMb ?? '--' }} MB)
              </span>
              <el-progress :percentage="overview?.jvm?.heapUsagePercent ?? 0" :stroke-width="14"
                           :format="(p) => (overview?.jvm?.heapUsagePercent ?? 0) + '%'" />
            </div>
            <div class="sub-metrics">
              <span>运行时长：{{ formatUptime(overview?.jvm?.uptimeSeconds) }}</span>
              <span>Java 版本：{{ overview?.jvm?.javaVersion || '--' }}</span>
            </div>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <!-- 引擎明细 -->
    <el-row class="monitor-row">
      <el-col :span="24">
        <el-card shadow="never">
          <template #header>扫描引擎明细（每 10 秒心跳）</template>
          <el-table v-loading="loading" :data="engines" border stripe empty-text="暂无在线引擎，请确认扫描引擎已启动">
            <el-table-column prop="engineId" label="引擎ID" width="280" show-overflow-tooltip />
            <el-table-column label="CPU" width="200">
              <template #default="{ row }">
                <el-progress :percentage="toNum(row.cpuPercent)" :stroke-width="10" :format="() => toNum(row.cpuPercent) + '%'" />
              </template>
            </el-table-column>
            <el-table-column label="内存" width="200">
              <template #default="{ row }">
                <el-progress :percentage="toNum(row.memoryPercent)" :stroke-width="10" :format="() => toNum(row.memoryPercent) + '%'" />
              </template>
            </el-table-column>
            <el-table-column label="活跃任务 / 容量" width="140" align="center">
              <template #default="{ row }">{{ row.activeTasks }} / {{ row.maxWorkers }}</template>
            </el-table-column>
            <el-table-column label="状态" width="100" align="center">
              <template #default="{ row }">
                <el-tag :type="isFresh(row.timestamp) ? 'success' : 'danger'" effect="plain">
                  {{ isFresh(row.timestamp) ? '在线' : '心跳超时' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="startedAt" label="启动时间戳" width="160">
              <template #default="{ row }">{{ formatTs(row.startedAt) }}</template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<script setup>
import { ref, onMounted, onBeforeUnmount, computed } from 'vue'
import { ElMessage } from 'element-plus'
import request from '@/utils/request'

const overview = ref(null)
const engines = ref([])
const loading = ref(false)
let pollTimer = null

async function fetchOverview() {
  try {
    const res = await request.get('/monitor/overview')
    if (res.code === 200) {
      overview.value = res.data
    }
  } catch (e) {
    // 监控数据获取失败时静默，保留上一次数据
  }
}

async function fetchEngines() {
  try {
    const res = await request.get('/monitor/engines')
    if (res.code === 200) {
      engines.value = res.data || []
    }
  } catch (e) {
    engines.value = []
  }
}

async function refresh() {
  loading.value = true
  await Promise.all([fetchOverview(), fetchEngines()])
  loading.value = false
}

// 页面不可见时暂停轮询，可见时立即刷新（与工作台保持一致）
function handleVisibility() {
  if (document.visibilityState === 'visible') {
    refresh()
    startPolling()
  } else {
    stopPolling()
  }
}

function startPolling() {
  if (pollTimer) return
  pollTimer = setInterval(refresh, 5000)
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

const fmt = (v, suffix = '') => (v === null || v === undefined ? '--' : `${v}${suffix}`)
const toNum = (v) => Math.max(0, Math.min(100, Math.round(Number(v) || 0)))

function queuePercent(key) {
  const depth = overview.value?.queue?.[key]
  if (depth === null || depth === undefined) return 0
  // 以 200 条为满刻度直观展示积压程度
  return Math.min(100, Math.round(depth * 100 / 200))
}

function isFresh(ts) {
  return ts && (Date.now() / 1000 - ts) <= 30
}

function formatTs(ts) {
  if (!ts) return '--'
  return new Date(ts * 1000).toLocaleString()
}

function formatUptime(seconds) {
  if (seconds === null || seconds === undefined) return '--'
  const d = Math.floor(seconds / 86400)
  const h = Math.floor((seconds % 86400) / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  if (d > 0) return `${d}天${h}小时`
  if (h > 0) return `${h}小时${m}分钟`
  return `${m}分钟`
}

onMounted(() => {
  refresh()
  startPolling()
  document.addEventListener('visibilitychange', handleVisibility)
})

onBeforeUnmount(() => {
  stopPolling()
  document.removeEventListener('visibilitychange', handleVisibility)
})
</script>

<style scoped>
.system-monitor { padding: 16px; }
.monitor-header { margin-bottom: 16px; }
.monitor-header h3 { margin: 0; color: #e2e8f0; }
.monitor-header p { margin: 6px 0 0; color: #94a3b8; font-size: 13px; }
.monitor-header-row { display: flex; justify-content: space-between; align-items: center; }
.header-status { display: flex; gap: 8px; }
.monitor-row { margin-bottom: 16px; }
.metric-item { text-align: center; padding: 20px 0; }
.metric-value { font-size: 32px; font-weight: bold; color: #4f8cf7; text-shadow: 0 0 18px rgba(79, 140, 247, 0.45); font-variant-numeric: tabular-nums; }
.metric-label { margin-top: 8px; color: #94a3b8; }
.queue-list { display: flex; flex-direction: column; gap: 18px; }
.queue-item { display: flex; flex-direction: column; gap: 6px; }
.queue-name { color: #cbd5e1; font-size: 13px; }
.sub-metrics { display: flex; gap: 24px; color: #94a3b8; font-size: 12px; margin-top: 12px; }
</style>
