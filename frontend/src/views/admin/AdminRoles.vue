<template>
  <div class="admin-roles">
    <!-- 搜索区域 -->
    <el-card shadow="never" class="search-card">
      <el-form :inline="true" :model="queryForm" @submit.prevent>
        <el-form-item label="关键字">
          <el-input v-model="queryForm.keyword" placeholder="角色名称/编码" clearable @keyup.enter="handleSearch" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="handleSearch">搜索</el-button>
          <el-button @click="handleReset">重置</el-button>
        </el-form-item>
      </el-form>
      <div>
        <el-button type="success" @click="openAddDialog" v-if="canAdd">新增角色</el-button>
      </div>
    </el-card>

    <!-- 角色列表表格 -->
    <el-card shadow="never" class="table-card">
      <el-table v-loading="loading" :data="roleList" border stripe empty-text="暂无角色数据">
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column prop="roleName" label="角色名称" min-width="150" />
        <el-table-column prop="roleCode" label="角色编码" min-width="120" />
        <el-table-column prop="description" label="描述" min-width="180" show-overflow-tooltip />
        <el-table-column label="操作" width="240" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openEditDialog(row)" v-if="canEdit">编辑</el-button>
            <el-button link type="warning" @click="openAssignPermissionDialog(row)" v-if="canAssign">分配权限</el-button>
            <el-button link type="danger" @click="handleDelete(row)" v-if="canDelete">删除</el-button>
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
            @size-change="fetchRoleList"
            @current-change="fetchRoleList"
        />
      </div>
    </el-card>

    <!-- 新增/编辑角色弹窗 -->
    <el-dialog v-model="dialogVisible" :title="dialogMode === 'add' ? '新增角色' : '编辑角色'" width="500px" :close-on-click-modal="false" @closed="resetForm">
      <el-form ref="formRef" :model="formData" :rules="formRules" label-width="100px">
        <el-form-item label="角色名称" prop="roleName">
          <el-input v-model="formData.roleName" placeholder="请输入角色名称" />
        </el-form-item>
        <el-form-item label="角色编码" prop="roleCode">
          <el-input v-model="formData.roleCode" placeholder="请输入角色编码，如 ADMIN" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="formData.description" type="textarea" :rows="3" placeholder="角色描述（可选）" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitLoading" @click="handleSubmit">确定</el-button>
      </template>
    </el-dialog>

    <!-- 分配权限弹窗 -->
    <el-dialog v-model="permDialogVisible" title="分配权限" width="500px">
      <el-tree
          ref="permTreeRef"
          :data="permTreeData"
          show-checkbox
          node-key="id"
          :props="{ label: 'permName', children: 'children' }"
          default-expand-all
      />
      <template #footer>
        <el-button @click="permDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="permLoading" @click="submitAssignPermission">确定</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted, computed, nextTick } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '@/utils/request'
import { useUserStore } from '@/store/user'

const userStore = useUserStore()

// 查询表单
const queryForm = reactive({
  pageNum: 1,
  pageSize: 10,
  keyword: ''
})

const roleList = ref([])
const total = ref(0)
const loading = ref(false)

// 权限判断
const canAdd = computed(() => userStore.hasPermission('role:add'))
const canEdit = computed(() => userStore.hasPermission('role:update'))
const canAssign = computed(() => userStore.hasPermission('role:assignPermission'))
const canDelete = computed(() => userStore.hasPermission('role:delete'))

// 新增/编辑弹窗
const dialogVisible = ref(false)
const dialogMode = ref('add')
const submitLoading = ref(false)
const formRef = ref(null)
const formData = reactive({
  id: null,
  roleName: '',
  roleCode: '',
  description: ''
})
const formRules = {
  roleName: [{ required: true, message: '请输入角色名称', trigger: 'blur' }],
  roleCode: [{ required: true, message: '请输入角色编码', trigger: 'blur' }]
}

// 分配权限弹窗
const permDialogVisible = ref(false)
const permLoading = ref(false)
const permTreeRef = ref(null)
const permTreeData = ref([])
const currentRoleId = ref(null)

onMounted(() => {
  fetchRoleList()
})

// 获取角色列表
async function fetchRoleList() {
  loading.value = true
  try {
    const params = {
      pageNum: queryForm.pageNum,
      pageSize: queryForm.pageSize,
      keyword: queryForm.keyword || undefined
    }
    const res = await request.get('/admin/roles', { params })
    if (res.code === 200) {
      roleList.value = res.data.records || []
      total.value = Number(res.data.total) || 0  // 后端 Long 统一序列化为字符串，分页需转数值
    } else {
      ElMessage.error(res.message || '获取角色列表失败')
    }
  } catch (e) {
    ElMessage.error('网络异常，请稍后重试')
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  queryForm.pageNum = 1
  fetchRoleList()
}

function handleReset() {
  queryForm.keyword = ''
  queryForm.pageNum = 1
  fetchRoleList()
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
    roleName: row.roleName,
    roleCode: row.roleCode,
    description: row.description || ''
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
        res = await request.post('/admin/roles', data)
      } else {
        res = await request.put('/admin/roles', data)
      }
      if (res.code === 200) {
        ElMessage.success(dialogMode.value === 'add' ? '新增成功' : '修改成功')
        dialogVisible.value = false
        fetchRoleList()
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
  Object.assign(formData, { id: null, roleName: '', roleCode: '', description: '' })
  if (formRef.value) formRef.value.clearValidate()
}

// 分配权限
async function openAssignPermissionDialog(row) {
  currentRoleId.value = row.id
  // 获取权限树
  try {
    const res = await request.get('/admin/permissions', { params: { pageNum: 1, pageSize: 1000 } })
    if (res.code === 200) {
      const list = res.data.records || []
      permTreeData.value = buildTree(list)
    } else {
      ElMessage.error(res.message || '获取权限失败')
    }
  } catch (e) {
    ElMessage.error('获取权限失败')
  }
  permDialogVisible.value = true
  // 回显该角色已有权限
  try {
    const res = await request.get(`/admin/roles/${row.id}/permissions`)
    if (res.code === 200 && Array.isArray(res.data)) {
      await nextTick()
      permTreeRef.value?.setCheckedKeys(res.data)
    }
  } catch (e) {
    ElMessage.error('获取已有权限失败')
  }
}

function buildTree(list) {
  const map = {}
  const roots = []
  list.forEach(item => {
    map[item.id] = { ...item, children: [] }
  })
  list.forEach(item => {
    if (item.parentId && map[item.parentId]) {
      map[item.parentId].children.push(map[item.id])
    } else {
      roots.push(map[item.id])
    }
  })
  return roots
}

async function submitAssignPermission() {
  // 父节点半选也必须提交，否则只勾子权限时菜单父级会丢失（保存后权限“缩水”）
  const checkedKeys = [...new Set([
    ...permTreeRef.value.getCheckedKeys(),
    ...permTreeRef.value.getHalfCheckedKeys()
  ])]
  if (checkedKeys.length === 0) {
    ElMessage.warning('请至少选择一个权限')
    return
  }
  permLoading.value = true
  try {
    const res = await request.post('/admin/roles/assignPermission', {
      roleId: currentRoleId.value,
      permissionIds: checkedKeys
    })
    if (res.code === 200) {
      ElMessage.success('权限分配成功')
      permDialogVisible.value = false
    } else {
      ElMessage.error(res.message || '分配失败')
    }
  } catch (e) {
    ElMessage.error('请求失败，请稍后重试')
  } finally {
    permLoading.value = false
  }
}

async function handleDelete(row) {
  try {
    await ElMessageBox.confirm(`确定删除角色 ${row.roleName} 吗？`, '删除确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    const res = await request.delete(`/admin/roles/${row.id}`)
    if (res.code === 200) {
      ElMessage.success('删除成功')
      fetchRoleList()
    } else {
      ElMessage.error(res.message || '删除失败')
    }
  } catch (e) {
    ElMessage.error('删除请求失败')
  }
}
</script>

<style scoped>
.admin-roles {
  padding: 16px;
}
.search-card {
  margin-bottom: 16px;
}
.pagination-wrapper {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
}
</style>