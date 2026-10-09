<template>
  <div class="asset-management">
    <!-- 搜索区域 -->
    <el-card shadow="never" class="search-card">
      <el-form :inline="true" :model="queryForm" @submit.prevent>
        <el-form-item label="关键字">
          <el-input v-model="queryForm.keyword" placeholder="资产名称/目标地址" clearable @keyup.enter="handleSearch" />
        </el-form-item>
        <el-form-item label="分组">
          <el-select v-model="queryForm.groupId" placeholder="全部分组" clearable style="width: 160px" @change="handleSearch">
            <el-option v-for="g in groupList" :key="g.id" :label="`${g.groupName} (${g.assetCount})`" :value="g.id" />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="handleSearch">搜索</el-button>
          <el-button @click="handleReset">重置</el-button>
        </el-form-item>
        <el-form-item>
          <el-button type="success" @click="openAddDialog" v-if="canAdd">新增资产</el-button>
          <el-button @click="openGroupDialog">分组管理</el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <!-- 资产表格 -->
    <el-card shadow="never">
      <!-- 批量操作栏 -->
      <div class="batch-bar" v-if="canDelete || canEdit">
        <el-button v-if="canEdit" type="primary" plain :disabled="selectedIds.length === 0" @click="openBatchGroupDialog">
          批量修改分组{{ selectedIds.length ? ` (${selectedIds.length})` : '' }}
        </el-button>
        <el-button v-if="canDelete" type="danger" plain :disabled="selectedIds.length === 0" @click="handleBatchDelete">
          批量删除{{ selectedIds.length ? ` (${selectedIds.length})` : '' }}
        </el-button>
        <span class="batch-tip">勾选表格左侧复选框后可批量操作</span>
      </div>

      <el-table
          ref="tableRef"
          v-loading="loading"
          :data="assetList"
          border
          stripe
          empty-text="暂无资产数据"
          @selection-change="handleSelectionChange"
      >
        <el-table-column type="selection" width="45" :selectable="() => canDelete || canEdit" />
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column prop="assetName" label="资产名称" min-width="150" show-overflow-tooltip />
        <el-table-column prop="target" label="目标地址" min-width="160" show-overflow-tooltip />
        <el-table-column prop="assetType" label="类型" width="100" />
        <el-table-column label="分组" width="130" show-overflow-tooltip>
          <template #default="{ row }">
            {{ groupName(row.groupId) }}
          </template>
        </el-table-column>
        <el-table-column prop="owner" label="负责人" width="100" />
        <el-table-column prop="status" label="状态" width="80">
          <template #default="{ row }">
            <el-tag :type="row.status === 1 ? 'success' : 'info'">{{ row.status === 1 ? '启用' : '禁用' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="200" fixed="right">
          <template #default="{ row }">
            <el-button link type="success" @click="goScan(row)">扫描</el-button>
            <el-button link type="primary" @click="openEditDialog(row)" v-if="canEdit">编辑</el-button>
            <el-button link type="danger" @click="handleDelete(row)" v-if="canDelete">删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination-wrapper">
        <el-pagination
            background
            layout="total, prev, pager, next"
            :total="total"
            v-model:current-page="queryForm.pageNum"
            v-model:page-size="queryForm.pageSize"
            :page-sizes="[10, 20, 50]"
            @size-change="fetchAssetList"
            @current-change="fetchAssetList"
        />
      </div>
    </el-card>

    <!-- 新增/编辑弹窗 -->
    <el-dialog v-model="dialogVisible" :title="dialogMode === 'add' ? '新增资产' : '编辑资产'" width="600px" :close-on-click-modal="false" @closed="resetForm">
      <el-form ref="formRef" :model="formData" :rules="formRules" label-width="100px">
        <el-form-item label="资产名称" prop="assetName">
          <el-input v-model="formData.assetName" placeholder="请输入资产名称" />
        </el-form-item>
        <el-form-item label="目标地址" prop="target">
          <el-input v-model="formData.target" placeholder="例如：192.168.1.1 或 example.com" />
        </el-form-item>
        <el-form-item label="资产类型" prop="assetType">
          <el-select v-model="formData.assetType" placeholder="请选择类型" style="width: 100%">
            <el-option label="IP" value="IP" />
            <el-option label="域名" value="DOMAIN" />
            <el-option label="URL" value="URL" />
          </el-select>
        </el-form-item>
        <el-form-item label="所属分组">
          <el-select v-model="formData.groupId" placeholder="未分组（可选）" clearable style="width: 100%">
            <el-option v-for="g in groupList" :key="g.id" :label="g.groupName" :value="g.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="负责人" prop="owner">
          <el-input v-model="formData.owner" placeholder="请输入负责人" />
        </el-form-item>
        <el-form-item label="状态" prop="status">
          <el-radio-group v-model="formData.status">
            <el-radio :label="1">启用</el-radio>
            <el-radio :label="0">禁用</el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitLoading" @click="handleSubmit">确定</el-button>
      </template>
    </el-dialog>

    <!-- 分组管理弹窗 -->
    <el-dialog v-model="groupDialogVisible" title="资产分组管理" width="640px" :close-on-click-modal="false">
      <div class="group-add-row">
        <el-input v-model="groupForm.groupName" placeholder="分组名称" style="width: 200px" />
        <el-input v-model="groupForm.description" placeholder="分组描述（可选）" style="width: 240px" />
        <el-button type="primary" @click="handleAddGroup">新增分组</el-button>
      </div>
      <el-table :data="groupList" border stripe empty-text="暂无分组" max-height="360">
        <el-table-column prop="groupName" label="分组名称" min-width="120" />
        <el-table-column prop="description" label="描述" min-width="140" show-overflow-tooltip />
        <el-table-column prop="assetCount" label="资产数" width="80" align="center" />
        <el-table-column label="操作" width="140" align="center">
          <template #default="{ row }">
            <el-button link type="primary" @click="startEditGroup(row)" v-if="canEdit">编辑</el-button>
            <el-button link type="danger" @click="handleDeleteGroup(row)" v-if="canDelete">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <!-- 批量修改分组弹窗 -->
    <el-dialog v-model="batchGroupDialogVisible" title="批量修改分组" width="420px" :close-on-click-modal="false">
      <el-form label-width="90px">
        <el-form-item label="目标分组">
          <el-select v-model="batchGroupTarget" placeholder="请选择目标分组（或移出分组）" style="width: 100%">
            <el-option label="移出分组（未分组）" :value="null" />
            <el-option v-for="g in groupList" :key="g.id" :label="g.groupName" :value="g.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="已选资产">
          <span>{{ selectedIds.length }} 个</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="batchGroupDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="batchGroupLoading" @click="handleBatchGroup">确定</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted, computed } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRouter } from 'vue-router'
import request from '@/utils/request'
import { useUserStore } from '@/store/user'

const router = useRouter()
const userStore = useUserStore()

const queryForm = reactive({
  pageNum: 1,
  pageSize: 10,
  keyword: '',
  groupId: null
})

const assetList = ref([])
const total = ref(0)
const loading = ref(false)

// 分组
const groupList = ref([])
const groupDialogVisible = ref(false)
const groupForm = reactive({ id: null, groupName: '', description: '' })

// 批量操作
const selectedIds = ref([])
const tableRef = ref(null)
const batchGroupDialogVisible = ref(false)
const batchGroupTarget = ref(null)
const batchGroupLoading = ref(false)

const dialogVisible = ref(false)
const dialogMode = ref('add')
const submitLoading = ref(false)
const formRef = ref(null)

const formData = reactive({
  id: null,
  assetName: '',
  target: '',
  assetType: '',
  groupId: null,
  owner: '',
  status: 1
})

const formRules = {
  assetName: [{ required: true, message: '请输入资产名称', trigger: 'blur' }],
  target: [{ required: true, message: '请输入目标地址', trigger: 'blur' }],
  assetType: [{ required: true, message: '请选择资产类型', trigger: 'change' }]
}

const canAdd = computed(() => userStore.hasPermission('asset:add'))
const canEdit = computed(() => userStore.hasPermission('asset:edit'))
const canDelete = computed(() => userStore.hasPermission('asset:delete'))

onMounted(() => {
  fetchAssetList()
  fetchGroupList()
})

async function fetchAssetList() {
  loading.value = true
  try {
    const params = {
      pageNum: queryForm.pageNum,
      pageSize: queryForm.pageSize,
      keyword: queryForm.keyword || undefined,
      groupId: queryForm.groupId || undefined
    }
    const res = await request.get('/assets', { params })
    if (res.code === 200) {
      assetList.value = res.data.records || []
      total.value = Number(res.data.total) || 0  // 后端 Long 统一序列化为字符串，分页需转数值
      // 同步分组计数
      fetchGroupList()
    } else {
      ElMessage.error(res.message || '获取资产列表失败')
    }
  } catch (e) {
    ElMessage.error('网络异常，请稍后重试')
  } finally {
    loading.value = false
  }
}

async function fetchGroupList() {
  try {
    const res = await request.get('/asset-groups')
    if (res.code === 200) {
      groupList.value = res.data || []
    }
  } catch (e) {
    // 分组接口失败不阻断资产列表
  }
}

function groupName(groupId) {
  if (!groupId) return '未分组'
  const g = groupList.value.find(item => item.id === groupId)
  return g ? g.groupName : groupId
}

function handleSelectionChange(rows) {
  selectedIds.value = rows.map(r => r.id)
}

function openBatchGroupDialog() {
  if (!selectedIds.value.length) return
  batchGroupTarget.value = null
  batchGroupDialogVisible.value = true
}

async function handleBatchGroup() {
  batchGroupLoading.value = true
  try {
    const res = await request.put('/assets/batch-group', {
      assetIds: selectedIds.value,
      groupId: batchGroupTarget.value
    })
    if (res.code === 200) {
      ElMessage.success(`成功更新 ${res.data} 个资产的分组`)
      batchGroupDialogVisible.value = false
      selectedIds.value = []
      fetchAssetList()
    } else {
      ElMessage.error(res.message || '批量修改分组失败')
    }
  } catch (e) {
    ElMessage.error('批量修改分组请求失败')
  } finally {
    batchGroupLoading.value = false
  }
}

async function handleBatchDelete() {
  if (!selectedIds.value.length) return
  try {
    await ElMessageBox.confirm(`确定删除选中的 ${selectedIds.value.length} 个资产吗？`, '批量删除确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    const res = await request.delete('/assets/batch', { data: selectedIds.value })
    if (res.code === 200) {
      ElMessage.success(`成功删除 ${res.data} 个资产`)
      selectedIds.value = []
      fetchAssetList()
    } else {
      ElMessage.error(res.message || '批量删除失败')
    }
  } catch (e) {
    ElMessage.error('批量删除请求失败')
  }
}

// ===== 分组管理 =====

function openGroupDialog() {
  groupDialogVisible.value = true
  fetchGroupList()
}

async function handleAddGroup() {
  if (!groupForm.groupName.trim()) {
    ElMessage.warning('请输入分组名称')
    return
  }
  try {
    const payload = { groupName: groupForm.groupName.trim(), description: groupForm.description || '' }
    const res = groupForm.id
        ? await request.put('/asset-groups', { ...payload, id: groupForm.id })
        : await request.post('/asset-groups', payload)
    if (res.code === 200) {
      ElMessage.success(groupForm.id ? '修改成功' : '新增成功')
      Object.assign(groupForm, { id: null, groupName: '', description: '' })
      fetchGroupList()
    } else {
      ElMessage.error(res.message || '操作失败')
    }
  } catch (e) {
    ElMessage.error('分组操作失败')
  }
}

function startEditGroup(row) {
  Object.assign(groupForm, { id: row.id, groupName: row.groupName, description: row.description || '' })
}

async function handleDeleteGroup(row) {
  try {
    await ElMessageBox.confirm(
        `删除分组「${row.groupName}」后，组内 ${row.assetCount} 个资产将变为未分组，确定删除吗？`,
        '删除分组', { type: 'warning' }
    )
  } catch {
    return
  }
  try {
    const res = await request.delete(`/asset-groups/${row.id}`)
    if (res.code === 200) {
      ElMessage.success('删除成功')
      if (queryForm.groupId === row.id) queryForm.groupId = null
      fetchGroupList()
      fetchAssetList()
    } else {
      ElMessage.error(res.message || '删除失败')
    }
  } catch (e) {
    ElMessage.error('删除请求失败')
  }
}

function handleSearch() {
  queryForm.pageNum = 1
  fetchAssetList()
}

function handleReset() {
  queryForm.keyword = ''
  queryForm.groupId = null
  queryForm.pageNum = 1
  fetchAssetList()
}

function openAddDialog() {
  dialogMode.value = 'add'
  resetForm()
  dialogVisible.value = true
}

function openEditDialog(row) {
  dialogMode.value = 'edit'
  Object.assign(formData, {
    id: row.id,
    assetName: row.assetName,
    target: row.target,
    assetType: row.assetType,
    groupId: row.groupId || null,
    owner: row.owner,
    status: row.status
  })
  dialogVisible.value = true
}

function goScan(row) {
  router.push({ path: '/tasks', query: { target: row.target } })
}

async function handleDelete(row) {
  try {
    await ElMessageBox.confirm('确定删除该资产吗？', '删除确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    const res = await request.delete(`/assets/${row.id}`)
    if (res.code === 200) {
      ElMessage.success('删除成功')
      fetchAssetList()
    } else {
      ElMessage.error(res.message || '删除失败')
    }
  } catch (e) {
    ElMessage.error('删除请求失败')
  }
}

async function handleSubmit() {
  if (!formRef.value) return
  await formRef.value.validate(async (valid) => {
    if (!valid) return
    submitLoading.value = true
    try {
      const data = { ...formData }
      let res
      if (dialogMode.value === 'add') {
        delete data.id
        res = await request.post('/assets', data)
      } else {
        res = await request.put('/assets', data)
      }
      if (res.code === 200) {
        ElMessage.success(dialogMode.value === 'add' ? '新增成功' : '修改成功')
        dialogVisible.value = false
        fetchAssetList()
      } else {
        ElMessage.error(res.message || '操作失败')
      }
    } catch (e) {
      ElMessage.error('提交失败，请检查网络')
    } finally {
      submitLoading.value = false
    }
  })
}

function resetForm() {
  Object.assign(formData, {
    id: null,
    assetName: '',
    target: '',
    assetType: '',
    groupId: null,
    owner: '',
    status: 1
  })
  if (formRef.value) formRef.value.clearValidate()
}
</script>

<style scoped>
.asset-management { padding: 16px; }
.search-card { margin-bottom: 16px; }
.pagination-wrapper { margin-top: 16px; display: flex; justify-content: flex-end; }
.batch-bar { margin-bottom: 12px; display: flex; align-items: center; gap: 12px; }
.batch-tip { color: #94a3b8; font-size: 12px; }
.group-add-row { display: flex; gap: 8px; margin-bottom: 12px; }
</style>
