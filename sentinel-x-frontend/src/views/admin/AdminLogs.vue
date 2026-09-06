<template>
  <div class="admin-logs">
    <!-- 筛选区域 -->
    <el-card shadow="never" class="filter-card">
      <el-form :inline="true" :model="queryForm" @submit.prevent>
        <el-form-item label="用户名">
          <el-input v-model="queryForm.username" placeholder="按用户名筛选" clearable @keyup.enter="handleSearch" />
        </el-form-item>
        <el-form-item label="请求路径">
          <el-input v-model="queryForm.path" placeholder="按路径筛选" clearable @keyup.enter="handleSearch" />
        </el-form-item>
        <el-form-item label="开始时间">
          <el-date-picker v-model="queryForm.startTime" type="datetime" placeholder="开始时间" style="width: 180px" />
        </el-form-item>
        <el-form-item label="结束时间">
          <el-date-picker v-model="queryForm.endTime" type="datetime" placeholder="结束时间" style="width: 180px" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="handleSearch">搜索</el-button>
          <el-button @click="handleReset">重置</el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <!-- 日志列表 -->
    <el-card shadow="never" class="table-card">
      <el-table v-loading="loading" :data="logList" border stripe empty-text="暂无日志数据">
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column prop="username" label="用户名" width="120" />
        <el-table-column prop="method" label="方法" width="80" />
        <el-table-column prop="path" label="路径" min-width="180" show-overflow-tooltip />
        <el-table-column prop="operation" label="操作" min-width="120" show-overflow-tooltip />
        <el-table-column prop="ip" label="IP" width="140" />
        <el-table-column prop="createTime" label="时间" width="180" />
        <el-table-column label="操作" width="100" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="viewDetail(row)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination-wrapper">
        <el-pagination
            background
            layout="total, prev, pager, next, sizes"
            :total="total"
            v-model:current-page="queryForm.pageNum"
            v-model:page-size="queryForm.pageSize"
            :page-sizes="[10, 20, 50, 100]"
            @size-change="fetchLogList"
            @current-change="fetchLogList"
        />
      </div>
    </el-card>

    <!-- 日志详情弹窗 -->
    <el-dialog v-model="detailDialogVisible" title="日志详情" width="700px">
      <el-descriptions :column="1" border>
        <el-descriptions-item label="用户名">{{ currentLog.username }}</el-descriptions-item>
        <el-descriptions-item label="IP">{{ currentLog.ip }}</el-descriptions-item>
        <el-descriptions-item label="路径">{{ currentLog.path }}</el-descriptions-item>
        <el-descriptions-item label="方法">{{ currentLog.method }}</el-descriptions-item>
        <el-descriptions-item label="操作">{{ currentLog.operation }}</el-descriptions-item>
        <el-descriptions-item label="参数">{{ currentLog.params }}</el-descriptions-item>
        <el-descriptions-item label="结果">{{ currentLog.result }}</el-descriptions-item>
        <el-descriptions-item label="时间">{{ currentLog.createTime }}</el-descriptions-item>
      </el-descriptions>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import request from '@/utils/request'

const queryForm = reactive({
  pageNum: 1,
  pageSize: 10,
  username: '',
  path: '',
  startTime: null,
  endTime: null
})

const logList = ref([])
const total = ref(0)
const loading = ref(false)

const detailDialogVisible = ref(false)
const currentLog = reactive({})

onMounted(() => {
  fetchLogList()
})

async function fetchLogList() {
  loading.value = true
  try {
    const params = {
      pageNum: queryForm.pageNum,
      pageSize: queryForm.pageSize,
      username: queryForm.username || undefined,
      path: queryForm.path || undefined,
      startTime: queryForm.startTime ? formatDate(queryForm.startTime) : undefined,
      endTime: queryForm.endTime ? formatDate(queryForm.endTime) : undefined
    }
    const res = await request.get('/admin/logs', { params })
    if (res.code === 200) {
      logList.value = res.data.records || []
      total.value = Number(res.data.total) || 0  // 后端 Long 统一序列化为字符串，分页需转数值
    } else {
      ElMessage.error(res.message || '获取日志列表失败')
    }
  } catch (e) {
    ElMessage.error('网络异常，请稍后重试')
  } finally {
    loading.value = false
  }
}

function formatDate(date) {
  const d = new Date(date)
  const year = d.getFullYear()
  const month = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  const hours = String(d.getHours()).padStart(2, '0')
  const minutes = String(d.getMinutes()).padStart(2, '0')
  const seconds = String(d.getSeconds()).padStart(2, '0')
  return `${year}-${month}-${day} ${hours}:${minutes}:${seconds}`
}

function handleSearch() {
  queryForm.pageNum = 1
  fetchLogList()
}

function handleReset() {
  Object.assign(queryForm, { pageNum: 1, username: '', path: '', startTime: null, endTime: null })
  fetchLogList()
}

function viewDetail(row) {
  Object.assign(currentLog, row)
  detailDialogVisible.value = true
}
</script>

<style scoped>
.admin-logs {
  padding: 16px;
}
.filter-card {
  margin-bottom: 16px;
}
.pagination-wrapper {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
}
</style>