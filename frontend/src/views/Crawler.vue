<template>
  <div class="crawler-page">
    <el-card shadow="never" class="toolbar-card">
      <div class="toolbar">
        <div class="left">
          <span class="toolbar-label">安全爬虫</span>
          <el-tag type="info">共 {{ total }} 条</el-tag>
        </div>
        <div class="right">
          <el-select v-model="queryForm.status" placeholder="状态筛选" clearable style="width: 140px" @change="handleSearch">
            <el-option label="运行中" value="RUNNING" />
            <el-option label="已完成" value="FINISHED" />
            <el-option label="失败" value="FAILED" />
            <el-option label="已停止" value="STOPPED" />
          </el-select>
          <el-input v-model="queryForm.keyword" placeholder="任务名/域名搜索" clearable style="width: 220px" @keyup.enter="handleSearch" />
          <el-button type="primary" @click="handleSearch">搜索</el-button>
          <el-button @click="loadTasks">刷新</el-button>
        </div>
      </div>
    </el-card>

    <el-card shadow="never" class="table-card">
      <el-table :data="tasks" v-loading="loading" border stripe>
        <el-table-column prop="id" label="ID" width="70" />
        <el-table-column prop="taskName" label="任务名" min-width="200" show-overflow-tooltip />
        <el-table-column prop="targetDomain" label="目标域名" width="180" show-overflow-tooltip />
        <el-table-column prop="status" label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)">{{ statusLabel(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="crawledUrls" label="URL" width="80" align="center" />
        <el-table-column prop="apiCount" label="API" width="80" align="center" />
        <el-table-column prop="jsCount" label="JS" width="70" align="center" />
        <el-table-column prop="sensitiveCount" label="敏感" width="70" align="center">
          <template #default="{ row }">
            <span :style="{ color: row.sensitiveCount > 0 ? '#e74c3c' : '', fontWeight: row.sensitiveCount > 0 ? 'bold' : 'normal' }">{{ row.sensitiveCount }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="elapsedSeconds" label="耗时(s)" width="100" align="center" />
        <el-table-column prop="createTime" label="创建时间" width="170" />
        <el-table-column label="操作" width="200" fixed="right">
          <template #default="{ row }">
            <el-button size="small" type="primary" @click="openDetail(row)">详情</el-button>
            <el-button size="small" type="danger" @click="handleDelete(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <el-pagination
        v-model:current-page="queryForm.pageNum"
        v-model:page-size="queryForm.pageSize"
        :total="total"
        :page-sizes="[10, 20, 50, 100]"
        layout="total, sizes, prev, pager, next, jumper"
        style="margin-top: 16px; justify-content: flex-end"
        @current-change="loadTasks"
        @size-change="loadTasks" />
    </el-card>

    <el-drawer v-model="detailVisible" size="85%" :title="'任务详情：' + (currentTask?.taskName || '')">
      <div v-if="currentTask" class="detail-body">
        <el-descriptions :column="4" border size="small">
          <el-descriptions-item label="ID">{{ currentTask.id }}</el-descriptions-item>
          <el-descriptions-item label="种子URL" :span="3">{{ currentTask.seedUrl }}</el-descriptions-item>
          <el-descriptions-item label="域名">{{ currentTask.targetDomain }}</el-descriptions-item>
          <el-descriptions-item label="状态">{{ statusLabel(currentTask.status) }}</el-descriptions-item>
          <el-descriptions-item label="爬取URL">{{ currentTask.crawledUrls }}</el-descriptions-item>
          <el-descriptions-item label="API数">{{ currentTask.apiCount }}</el-descriptions-item>
          <el-descriptions-item label="敏感数">{{ currentTask.sensitiveCount }}</el-descriptions-item>
        </el-descriptions>

        <el-tabs v-model="activeTab" style="margin-top: 16px">
          <el-tab-pane label="发现" name="findings">
            <el-radio-group v-model="findingType" size="small" style="margin-bottom: 12px">
              <el-radio-button label="">全部</el-radio-button>
              <el-radio-button label="SENSITIVE">敏感路径</el-radio-button>
              <el-radio-button label="API">API 路由</el-radio-button>
              <el-radio-button label="JS">JS 文件</el-radio-button>
              <el-radio-button label="FORM">表单</el-radio-button>
              <el-radio-button label="COMMENT">注释</el-radio-button>
            </el-radio-group>

            <el-table :data="filteredFindings" v-loading="findingsLoading" border stripe max-height="600">
              <el-table-column prop="findingType" label="类型" width="110">
                <template #default="{ row }">
                  <el-tag size="small">{{ row.findingType }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="riskLevel" label="风险" width="100">
                <template #default="{ row }">
                  <el-tag size="small" :type="riskType(row.riskLevel)">{{ row.riskLevel }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="value" label="内容" min-width="400" show-overflow-tooltip />
              <el-table-column prop="sourceUrl" label="来源" width="300" show-overflow-tooltip />
            </el-table>
          </el-tab-pane>

          <el-tab-pane label="页面" name="pages">
            <el-table :data="pages" v-loading="pagesLoading" border stripe max-height="600">
              <el-table-column prop="depth" label="深度" width="70" align="center" />
              <el-table-column prop="status" label="状态码" width="90" align="center" />
              <el-table-column prop="url" label="URL" min-width="400" show-overflow-tooltip />
              <el-table-column prop="title" label="标题" width="200" show-overflow-tooltip />
              <el-table-column prop="contentLength" label="大小" width="100" align="right" />
            </el-table>
          </el-tab-pane>
        </el-tabs>
      </div>
    </el-drawer>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  listCrawlTasks, getCrawlTask, listCrawlFindings, listCrawlPages, deleteCrawlTask
} from '@/api/crawler'

const loading = ref(false)
const tasks = ref([])
const total = ref(0)
const queryForm = reactive({ pageNum: 1, pageSize: 10, status: '', keyword: '' })

const detailVisible = ref(false)
const currentTask = ref(null)
const activeTab = ref('findings')
const findingType = ref('')
const findings = ref([])
const findingsLoading = ref(false)
const pages = ref([])
const pagesLoading = ref(false)

const filteredFindings = computed(() => {
  if (!findingType.value) return findings.value
  return findings.value.filter(f => f.findingType === findingType.value)
})

const statusLabel = (s) => ({ RUNNING: '运行中', FINISHED: '已完成', FAILED: '失败', STOPPED: '已停止' }[s] || s)
const statusType = (s) => ({ RUNNING: 'warning', FINISHED: 'success', FAILED: 'danger', STOPPED: 'info' }[s] || 'info')
const riskType = (s) => ({ HIGH: 'danger', MEDIUM: 'warning', LOW: 'success', INFO: 'info' }[s] || 'info')

async function loadTasks() {
  loading.value = true
  try {
    const res = await listCrawlTasks(queryForm)
    const data = res.data?.data || res.data || {}
    tasks.value = data.records || []
    total.value = data.total || 0
  } catch (e) {
    ElMessage.error(e?.message || '加载失败')
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  queryForm.pageNum = 1
  loadTasks()
}

async function openDetail(row) {
  detailVisible.value = true
  activeTab.value = 'findings'
  findingType.value = ''
  try {
    const res = await getCrawlTask(row.id)
    currentTask.value = res.data?.data || res.data
    await Promise.all([loadFindings(row.id), loadPages(row.id)])
  } catch (e) {
    ElMessage.error('加载详情失败')
  }
}

async function loadFindings(taskId) {
  findingsLoading.value = true
  try {
    const res = await listCrawlFindings(taskId)
    findings.value = res.data?.data || res.data || []
  } finally {
    findingsLoading.value = false
  }
}

async function loadPages(taskId) {
  pagesLoading.value = true
  try {
    const res = await listCrawlPages(taskId)
    pages.value = res.data?.data || res.data || []
  } finally {
    pagesLoading.value = false
  }
}

async function handleDelete(row) {
  try {
    await ElMessageBox.confirm('确认删除任务「' + row.taskName + '」？', '提示', { type: 'warning' })
  } catch { return }
  try {
    await deleteCrawlTask(row.id)
    ElMessage.success('删除成功')
    loadTasks()
  } catch (e) {
    ElMessage.error('删除失败')
  }
}

onMounted(loadTasks)
</script>

<style scoped>
.crawler-page { padding: 16px; }
.toolbar-card { margin-bottom: 16px; }
.toolbar { display: flex; justify-content: space-between; align-items: center; }
.toolbar .left { display: flex; align-items: center; gap: 12px; }
.toolbar .right { display: flex; gap: 8px; align-items: center; }
.toolbar-label { font-weight: 600; font-size: 16px; }
.detail-body { padding: 8px; }
</style>
