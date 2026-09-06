<template>
  <div class="admin-users">
    <!-- 搜索与筛选区域 -->
    <el-card shadow="never" class="search-card">
      <el-form :inline="true" :model="queryForm" @submit.prevent>
        <el-form-item label="用户名">
          <el-input
              v-model="queryForm.username"
              placeholder="搜索用户名"
              clearable
              @keyup.enter="handleSearch"
          />
        </el-form-item>
        <el-form-item label="状态">
          <el-select v-model="queryForm.status" placeholder="全部" clearable style="width: 120px">
            <el-option label="正常" :value="1" />
            <el-option label="禁用" :value="0" />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="handleSearch">搜索</el-button>
          <el-button @click="handleReset">重置</el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <!-- 用户列表表格 -->
    <el-card shadow="never" class="table-card">
      <el-table v-loading="loading" :data="userList" border stripe empty-text="暂无用户数据">
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column prop="username" label="用户名" min-width="150" show-overflow-tooltip />
        <el-table-column prop="status" label="状态" width="90">
          <template #default="{ row }">
            <el-tag :type="row.status === 1 ? 'success' : 'danger'">
              {{ row.status === 1 ? '正常' : '禁用' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="lastLoginIp" label="最后登录IP" width="140" />
        <el-table-column prop="lastLoginTime" label="最后登录时间" width="180" />
        <el-table-column label="操作" width="240" fixed="right">
          <template #default="{ row }">
            <el-button
                link
                type="primary"
                @click="openEditStatusDialog(row)"
                v-if="canStatus"
            >
              {{ row.status === 1 ? '禁用' : '启用' }}
            </el-button>
            <el-button
                link
                type="warning"
                @click="openResetPasswordDialog(row)"
                v-if="canReset"
            >
              重置密码
            </el-button>
            <el-button
                link
                type="primary"
                @click="openAssignRoleDialog(row)"
                v-if="canAssign"
            >
              分配角色
            </el-button>
            <el-button
                link
                type="danger"
                @click="handleDelete(row)"
                v-if="canDelete"
            >
              删除
            </el-button>
          </template>
        </el-table-column>
      </el-table>

      <!-- 分页 -->
      <div class="pagination-wrapper">
        <el-pagination
            background
            layout="total, prev, pager, next, sizes"
            :total="total"
            v-model:current-page="queryForm.pageNum"
            v-model:page-size="queryForm.pageSize"
            :page-sizes="[10, 20, 50, 100]"
            @size-change="fetchUserList"
            @current-change="fetchUserList"
        />
      </div>
    </el-card>

    <!-- 修改状态弹窗 -->
    <el-dialog v-model="statusDialogVisible" title="修改用户状态" width="400px">
      <p>确定要{{ statusForm.status === 1 ? '启用' : '禁用' }}用户 {{ statusForm.username }} 吗？</p>
      <template #footer>
        <el-button @click="statusDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="statusLoading" @click="submitStatus">确定</el-button>
      </template>
    </el-dialog>

    <!-- 重置密码弹窗 -->
    <el-dialog v-model="resetDialogVisible" title="重置密码" width="400px">
      <el-form :model="resetForm" label-width="100px">
        <el-form-item label="新密码">
          <el-input v-model="resetForm.newPassword" type="password" placeholder="请输入新密码（至少6位）" show-password />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="resetDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="resetLoading" @click="submitResetPassword">确定</el-button>
      </template>
    </el-dialog>

    <!-- 分配角色弹窗 -->
    <el-dialog v-model="assignDialogVisible" title="分配角色" width="500px">
      <el-form label-width="100px">
        <el-form-item label="用户">
          <span>{{ assignForm.username }}</span>
        </el-form-item>
        <el-form-item label="角色">
          <el-select
              v-model="assignForm.roleIds"
              multiple
              placeholder="请选择角色"
              style="width: 100%"
          >
            <el-option
                v-for="role in roleOptions"
                :key="role.id"
                :label="role.roleName"
                :value="role.id"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="assignDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="assignLoading" @click="submitAssignRole">确定</el-button>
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

// 查询表单
const queryForm = reactive({
  pageNum: 1,
  pageSize: 10,
  username: '',
  status: null
})

// 用户列表数据
const userList = ref([])
const total = ref(0)
const loading = ref(false)

// 权限判断
const canStatus = computed(() => userStore.hasPermission('user:status'))
const canReset = computed(() => userStore.hasPermission('user:resetPassword'))
const canAssign = computed(() => userStore.hasPermission('role:assignUser'))
const canDelete = computed(() => userStore.hasPermission('user:delete'))

// 修改状态相关
const statusDialogVisible = ref(false)
const statusLoading = ref(false)
const statusForm = reactive({ userId: null, username: '', status: 1 })

// 重置密码相关
const resetDialogVisible = ref(false)
const resetLoading = ref(false)
const resetForm = reactive({ userId: null, username: '', newPassword: '' })

// 分配角色相关
const assignDialogVisible = ref(false)
const assignLoading = ref(false)
const assignForm = reactive({ userId: null, username: '', roleIds: [] })
const roleOptions = ref([])

// 页面加载
onMounted(() => {
  fetchUserList()
})

// 获取用户列表
async function fetchUserList() {
  loading.value = true
  try {
    const params = {
      pageNum: queryForm.pageNum,
      pageSize: queryForm.pageSize,
      username: queryForm.username || undefined,
      status: queryForm.status !== null && queryForm.status !== '' ? queryForm.status : undefined
    }
    const res = await request.get('/admin/users', { params })
    if (res.code === 200) {
      userList.value = res.data.records || []
      total.value = Number(res.data.total) || 0  // 后端 Long 统一序列化为字符串，分页需转数值
    } else {
      ElMessage.error(res.message || '获取用户列表失败')
    }
  } catch (e) {
    ElMessage.error('网络异常，请稍后重试')
  } finally {
    loading.value = false
  }
}

// 搜索
function handleSearch() {
  queryForm.pageNum = 1
  fetchUserList()
}

// 重置搜索
function handleReset() {
  queryForm.username = ''
  queryForm.status = null
  queryForm.pageNum = 1
  fetchUserList()
}

// 打开修改状态弹窗
function openEditStatusDialog(row) {
  statusForm.userId = row.id
  statusForm.username = row.username
  statusForm.status = row.status === 1 ? 0 : 1  // 切换状态
  statusDialogVisible.value = true
}

// 提交状态修改
async function submitStatus() {
  statusLoading.value = true
  try {
    const res = await request.put('/admin/users/status', {
      userId: statusForm.userId,
      status: statusForm.status
    })
    if (res.code === 200) {
      ElMessage.success('状态修改成功')
      statusDialogVisible.value = false
      fetchUserList()
    } else {
      ElMessage.error(res.message || '状态修改失败')
    }
  } catch (e) {
    ElMessage.error('请求失败，请稍后重试')
  } finally {
    statusLoading.value = false
  }
}

// 打开重置密码弹窗
function openResetPasswordDialog(row) {
  resetForm.userId = row.id
  resetForm.username = row.username
  resetForm.newPassword = ''
  resetDialogVisible.value = true
}

// 提交重置密码
async function submitResetPassword() {
  if (!resetForm.newPassword || resetForm.newPassword.length < 6) {
    ElMessage.warning('新密码至少6位')
    return
  }
  resetLoading.value = true
  try {
    const res = await request.put('/admin/users/resetPassword', {
      userId: resetForm.userId,
      newPassword: resetForm.newPassword
    })
    if (res.code === 200) {
      ElMessage.success('密码重置成功')
      resetDialogVisible.value = false
    } else {
      ElMessage.error(res.message || '重置失败')
    }
  } catch (e) {
    ElMessage.error('请求失败，请稍后重试')
  } finally {
    resetLoading.value = false
  }
}

// 打开分配角色弹窗
async function openAssignRoleDialog(row) {
  assignForm.userId = row.id
  assignForm.username = row.username
  assignForm.roleIds = []
  // 获取所有角色
  try {
    const res = await request.get('/admin/roles', { params: { pageNum: 1, pageSize: 100 } })
    if (res.code === 200) {
      roleOptions.value = res.data.records || []
    } else {
      ElMessage.error(res.message || '获取角色列表失败')
    }
  } catch (e) {
    ElMessage.error('获取角色列表失败')
  }
  assignDialogVisible.value = true
}

// 提交分配角色
async function submitAssignRole() {
  if (assignForm.roleIds.length === 0) {
    ElMessage.warning('请至少选择一个角色')
    return
  }
  assignLoading.value = true
  try {
    const res = await request.post('/admin/roles/assignUser', {
      userId: assignForm.userId,
      roleIds: assignForm.roleIds
    })
    if (res.code === 200) {
      ElMessage.success('分配成功')
      assignDialogVisible.value = false
      fetchUserList()
    } else {
      ElMessage.error(res.message || '分配失败')
    }
  } catch (e) {
    ElMessage.error('请求失败，请稍后重试')
  } finally {
    assignLoading.value = false
  }
}

// 删除用户
async function handleDelete(row) {
  try {
    await ElMessageBox.confirm(`确定删除用户 ${row.username} 吗？`, '删除确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    const res = await request.delete(`/admin/users/${row.id}`)
    if (res.code === 200) {
      ElMessage.success('删除成功')
      // 如果当前页删空，回退一页
      if (userList.value.length === 1 && queryForm.pageNum > 1) {
        queryForm.pageNum -= 1
      }
      fetchUserList()
    } else {
      ElMessage.error(res.message || '删除失败')
    }
  } catch (e) {
    ElMessage.error('删除请求失败')
  }
}
</script>

<style scoped>
.admin-users {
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