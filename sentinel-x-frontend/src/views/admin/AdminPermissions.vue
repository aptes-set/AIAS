<template>
  <div class="admin-permissions">
    <el-card shadow="never" class="toolbar-card">
      <div class="toolbar">
        <el-button type="success" @click="openAddDialog" v-if="canAdd">新增权限</el-button>
      </div>
    </el-card>

    <el-card shadow="never" class="table-card">
      <el-table v-loading="loading" :data="permList" border stripe empty-text="暂无权限数据">
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column prop="permName" label="权限名称" min-width="150" />
        <el-table-column prop="permCode" label="权限编码" min-width="150" />
        <el-table-column prop="permType" label="类型" width="100" />
        <el-table-column prop="path" label="路径" min-width="150" />
        <el-table-column prop="method" label="方法" width="90" />
        <el-table-column label="操作" width="180" fixed="right">
          <template #default="{ row }">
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
            @size-change="fetchPermList"
            @current-change="fetchPermList"
        />
      </div>
    </el-card>

    <!-- 新增/编辑权限弹窗 -->
    <el-dialog v-model="dialogVisible" :title="dialogMode === 'add' ? '新增权限' : '编辑权限'" width="550px" :close-on-click-modal="false" @closed="resetForm">
      <el-form ref="formRef" :model="formData" :rules="formRules" label-width="100px">
        <el-form-item label="权限名称" prop="permName">
          <el-input v-model="formData.permName" placeholder="如：用户列表" />
        </el-form-item>
        <el-form-item label="权限编码" prop="permCode">
          <el-input v-model="formData.permCode" placeholder="如：user:list" />
        </el-form-item>
        <el-form-item label="类型">
          <el-select v-model="formData.permType" placeholder="请选择类型" style="width: 100%">
            <el-option label="API" value="API" />
            <el-option label="菜单" value="MENU" />
            <el-option label="按钮" value="BUTTON" />
          </el-select>
        </el-form-item>
        <el-form-item label="父级ID">
          <el-input v-model="formData.parentId" placeholder="父级ID，不填为顶级" />
        </el-form-item>
        <el-form-item label="路径">
          <el-input v-model="formData.path" placeholder="如：/api/users" />
        </el-form-item>
        <el-form-item label="方法">
          <el-select v-model="formData.method" placeholder="请选择方法" style="width: 100%">
            <el-option label="GET" value="GET" />
            <el-option label="POST" value="POST" />
            <el-option label="PUT" value="PUT" />
            <el-option label="DELETE" value="DELETE" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitLoading" @click="handleSubmit">确定</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted, computed } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '@/utils/request'
import { useUserStore } from '@/store/user'

const userStore = useUserStore()

const queryForm = reactive({ pageNum: 1, pageSize: 10 })
const permList = ref([])
const total = ref(0)
const loading = ref(false)

const canAdd = computed(() => userStore.hasPermission('permission:add'))
const canEdit = computed(() => userStore.hasPermission('permission:update'))
const canDelete = computed(() => userStore.hasPermission('permission:delete'))

const dialogVisible = ref(false)
const dialogMode = ref('add')
const submitLoading = ref(false)
const formRef = ref(null)
const formData = reactive({
  id: null,
  permName: '',
  permCode: '',
  permType: 'API',
  parentId: 0,
  path: '',
  method: ''
})
const formRules = {
  permName: [{ required: true, message: '请输入权限名称', trigger: 'blur' }],
  permCode: [{ required: true, message: '请输入权限编码', trigger: 'blur' }]
}

onMounted(() => {
  fetchPermList()
})

async function fetchPermList() {
  loading.value = true
  try {
    const res = await request.get('/admin/permissions', { params: queryForm })
    if (res.code === 200) {
      permList.value = res.data.records || []
      total.value = Number(res.data.total) || 0  // 后端 Long 统一序列化为字符串，分页需转数值
    } else {
      ElMessage.error(res.message || '获取权限列表失败')
    }
  } catch (e) {
    ElMessage.error('网络异常，请稍后重试')
  } finally {
    loading.value = false
  }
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
    permName: row.permName,
    permCode: row.permCode,
    permType: row.permType,
    parentId: row.parentId,
    path: row.path,
    method: row.method
  })
  dialogVisible.value = true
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
        res = await request.post('/admin/permissions', data)
      } else {
        res = await request.put('/admin/permissions', data)
      }
      if (res.code === 200) {
        ElMessage.success(dialogMode.value === 'add' ? '新增成功' : '修改成功')
        dialogVisible.value = false
        fetchPermList()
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
  Object.assign(formData, { id: null, permName: '', permCode: '', permType: 'API', parentId: 0, path: '', method: '' })
  if (formRef.value) formRef.value.clearValidate()
}

async function handleDelete(row) {
  try {
    await ElMessageBox.confirm(`确定删除权限 ${row.permName} 吗？`, '删除确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    const res = await request.delete(`/admin/permissions/${row.id}`)
    if (res.code === 200) {
      ElMessage.success('删除成功')
      fetchPermList()
    } else {
      ElMessage.error(res.message || '删除失败')
    }
  } catch (e) {
    ElMessage.error('删除请求失败')
  }
}
</script>

<style scoped>
.admin-permissions {
  padding: 16px;
}
.toolbar-card {
  margin-bottom: 16px;
}
.pagination-wrapper {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
}
</style>