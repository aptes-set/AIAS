<template>
  <div class="user-center">
    <!-- 个人信息卡片 -->
    <el-card shadow="never" class="profile-card">
      <template #header>
        <div class="profile-header">
          <span>个人信息</span>
          <el-button size="small" :loading="refreshPermLoading" @click="handleRefreshPermissions">
            刷新权限
          </el-button>
        </div>
      </template>
      <el-alert
          v-if="profile.mustChangePassword"
          title="首次登录（或密码被重置）：请尽快修改密码后再使用系统其他功能"
          type="warning" :closable="false" show-icon class="force-change-alert"
      />
      <el-descriptions :column="1" border>
        <el-descriptions-item label="用户名">{{ profile.username || '暂无' }}</el-descriptions-item>
        <el-descriptions-item label="状态">
          <el-tag :type="profile.status === 1 ? 'success' : 'danger'">
            {{ profile.status === 1 ? '正常' : '禁用' }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="最后登录IP">{{ profile.lastLoginIp || '暂无' }}</el-descriptions-item>
        <el-descriptions-item label="最后登录时间">{{ profile.lastLoginTime || '暂无' }}</el-descriptions-item>
      </el-descriptions>
    </el-card>

    <!-- 修改密码卡片 -->
    <el-card shadow="never" class="password-card">
      <template #header>
        <span>修改密码</span>
      </template>
      <el-form
          ref="passwordFormRef"
          :model="passwordForm"
          :rules="passwordRules"
          label-width="100px"
          style="max-width: 500px"
      >
        <el-form-item label="旧密码" prop="oldPassword">
          <el-input
              v-model="passwordForm.oldPassword"
              type="password"
              placeholder="请输入旧密码"
              show-password
          />
        </el-form-item>
        <el-form-item label="新密码" prop="newPassword">
          <el-input
              v-model="passwordForm.newPassword"
              type="password"
              placeholder="请输入新密码（至少6位）"
              show-password
          />
        </el-form-item>
        <el-form-item label="确认新密码" prop="confirmPassword">
          <el-input
              v-model="passwordForm.confirmPassword"
              type="password"
              placeholder="请再次输入新密码"
              show-password
          />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="passwordLoading" @click="handleUpdatePassword">
            修改密码
          </el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <!-- 积分钱包（AI 商业化）：余额 / 充值 / 流水 -->
    <el-card shadow="never" class="wallet-card">
      <template #header>
        <div class="profile-header">
          <span>积分钱包（AI 分析消耗）</span>
          <el-button size="small" type="primary" @click="rechargeDialogVisible = true">充值</el-button>
        </div>
      </template>
      <div class="wallet-summary">
        <div class="wallet-balance">
          <span class="wallet-label">当前余额</span>
          <span class="wallet-value">{{ wallet.balance }}</span>
          <span class="wallet-unit">积分</span>
        </div>
        <div class="wallet-meta">
          <span>累计充值：{{ wallet.totalCharged }}</span>
          <span>累计消费：{{ wallet.totalConsumed }}</span>
          <span>汇率：{{ wallet.creditsPerYuan }} 积分/元</span>
        </div>
      </div>
      <el-alert
          type="info" :closable="false" show-icon
          title="微信/支付宝商户审核通过前，可使用「模拟支付」完成充值链路联调"
          class="wallet-tip"
      />
      <el-table :data="transactions" size="small" max-height="280" class="txn-table">
        <el-table-column prop="createTime" label="时间" width="165" />
        <el-table-column label="类型" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="txnTagType(row.type)">{{ txnLabel(row.type) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="变动" width="110">
          <template #default="{ row }">
            <span :class="Number(row.amount) >= 0 ? 'txn-in' : 'txn-out'">{{ row.amount }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="balanceAfter" label="余额" width="110" />
        <el-table-column prop="remark" label="说明" min-width="200" show-overflow-tooltip />
      </el-table>
    </el-card>

    <!-- 充值对话框 -->
    <el-dialog v-model="rechargeDialogVisible" title="积分充值" width="420px">
      <el-form label-width="90px">
        <el-form-item label="充值金额">
          <el-input-number v-model="rechargeForm.amount" :min="1" :max="50000" :precision="2" style="width: 220px" />
          <span class="wallet-unit">元 ≈ {{ (rechargeForm.amount || 0) * wallet.creditsPerYuan }} 积分</span>
        </el-form-item>
        <el-form-item label="支付方式">
          <el-radio-group v-model="rechargeForm.channel">
            <el-radio-button value="wechat" disabled>微信支付（商户审核中）</el-radio-button>
            <el-radio-button value="alipay" disabled>支付宝（商户审核中）</el-radio-button>
            <el-radio-button value="mock">模拟支付（联调）</el-radio-button>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="rechargeDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="rechargeLoading" @click="handleRecharge">确认充值</el-button>
      </template>
    </el-dialog>

    <!-- 退出登录 -->
    <el-card shadow="never" class="logout-card">
      <template #header>
        <span>账号操作</span>
      </template>
      <div class="account-actions">
        <el-button type="primary" :loading="switchLoading" @click="handleSwitchAccount">
          切换账号
        </el-button>
        <el-button type="danger" :loading="logoutLoading" @click="handleLogout">
          退出登录
        </el-button>
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRouter } from 'vue-router'
import request from '@/utils/request'
import { useUserStore } from '@/store/user'
import { fetchWalletBalance, fetchWalletTransactions, createRechargeOrder, mockPay } from '@/api/aiSaas'

const router = useRouter()
const userStore = useUserStore()

// ===== 积分钱包（AI 商业化） =====
const wallet = reactive({ balance: 0, totalCharged: 0, totalConsumed: 0, creditsPerYuan: 10 })
const transactions = ref([])
const rechargeDialogVisible = ref(false)
const rechargeLoading = ref(false)
const rechargeForm = reactive({ channel: 'mock', amount: 50 })

async function fetchWallet() {
  try {
    const res = await fetchWalletBalance()
    if (res.code === 200 && res.data) {
      Object.assign(wallet, res.data)
    }
  } catch (e) { /* 钱包接口异常不阻塞个人信息展示 */ }
}

async function fetchTransactions() {
  try {
    const res = await fetchWalletTransactions(1, 20)
    if (res.code === 200) {
      transactions.value = (res.data?.records || []).map(t => ({
        ...t,
        createTime: String(t.createTime || '').replace('T', ' ').slice(0, 19)
      }))
    }
  } catch (e) { /* 忽略 */ }
}

async function handleRecharge() {
  rechargeLoading.value = true
  try {
    const res = await createRechargeOrder(rechargeForm.channel, rechargeForm.amount)
    if (res.code === 200 && res.data) {
      const order = res.data
      if (order.channel === 'mock') {
        const payRes = await mockPay(order.outTradeNo)
        if (payRes.code === 200) {
          ElMessage.success(`充值成功，到账 ${order.credits} 积分`)
          rechargeDialogVisible.value = false
          fetchWallet()
          fetchTransactions()
        }
      } else {
        // 真实渠道接入后：此处跳转 order.payUrl 唤起收银台
        ElMessage.info('支付渠道商户审核中，订单已创建（' + order.outTradeNo + '）')
      }
    }
  } finally {
    rechargeLoading.value = false
  }
}

function txnLabel(type) {
  return { recharge: '充值', consume: '消费', refund: '退款', grant: '赠送' }[type] || type
}

function txnTagType(type) {
  return type === 'consume' ? 'warning' : 'success'
}

// 个人信息
const profile = reactive({
  username: '',
  status: 0,
  lastLoginIp: '',
  lastLoginTime: '',
  mustChangePassword: false
})

// 刷新权限按钮状态
const refreshPermLoading = ref(false)

// 立即拉取最新权限并更新前端缓存
async function handleRefreshPermissions() {
  refreshPermLoading.value = true
  try {
    const ok = await userStore.refreshPermissions()
    if (ok) {
      ElMessage.success(`权限已刷新（共 ${userStore.permissions.length} 项）`)
    } else {
      ElMessage.error('权限刷新失败，请稍后重试')
    }
  } finally {
    refreshPermLoading.value = false
  }
}

// 修改密码表单
const passwordFormRef = ref(null)
const passwordLoading = ref(false)
const passwordForm = reactive({
  oldPassword: '',
  newPassword: '',
  confirmPassword: ''
})

// 退出登录状态
const logoutLoading = ref(false)
const switchLoading = ref(false)

// 校验：确认密码必须与新密码一致
const validateConfirmPassword = (rule, value, callback) => {
  if (value !== passwordForm.newPassword) {
    callback(new Error('两次输入的密码不一致'))
  } else {
    callback()
  }
}

const passwordRules = {
  oldPassword: [{ required: true, message: '请输入旧密码', trigger: 'blur' }],
  newPassword: [
    { required: true, message: '请输入新密码', trigger: 'blur' },
    { min: 6, max: 30, message: '密码长度必须在6-30之间', trigger: 'blur' }
  ],
  confirmPassword: [
    { required: true, message: '请再次输入新密码', trigger: 'blur' },
    { validator: validateConfirmPassword, trigger: 'blur' }
  ]
}

// 页面加载时获取个人信息
onMounted(() => {
  fetchProfile()
  fetchWallet()
  fetchTransactions()
})

// 获取个人信息
async function fetchProfile() {
  try {
    const res = await request.get('/user/profile')
    if (res.code === 200 && res.data) {
      Object.assign(profile, res.data)
    } else {
      ElMessage.error(res.message || '获取个人信息失败')
    }
  } catch (e) {
    ElMessage.error('网络异常，请稍后重试')
  }
}

// 修改密码
async function handleUpdatePassword() {
  if (!passwordFormRef.value) return
  await passwordFormRef.value.validate(async (valid) => {
    if (!valid) return
    passwordLoading.value = true
    try {
      const res = await request.put('/user/password', {
        oldPassword: passwordForm.oldPassword,
        newPassword: passwordForm.newPassword
      })
      if (res.code === 200) {
        ElMessage.success('密码修改成功，请重新登录')
        passwordForm.oldPassword = ''
        passwordForm.newPassword = ''
        passwordForm.confirmPassword = ''
        // 显式清除强制改密标志：logout 会清理，这里兜底防止守卫把用户再次拦回改密页
        localStorage.removeItem('must_change_password')
        userStore.logout()
        localStorage.removeItem('access_token')
        localStorage.removeItem('refresh_token')
        router.push('/login')
      } else {
        ElMessage.error(res.message || '修改密码失败')
      }
    } catch (e) {
      ElMessage.error('修改密码请求失败，请稍后重试')
    } finally {
      passwordLoading.value = false
    }
  })
}

// 切换账号：清除本地状态并跳转登录页
async function handleSwitchAccount() {
  switchLoading.value = true
  try {
    const token = localStorage.getItem('access_token')
    if (token) {
      // 调用后端退出接口，清理当前账户会话，释放设备名额
      await request.post('/auth/logout', null, {
        headers: { Authorization: `Bearer ${token}` }
      })
    }
    // 无论后端是否成功，都清除前端状态并跳转登录页
    userStore.logout()
    localStorage.removeItem('access_token')
    localStorage.removeItem('refresh_token')
    ElMessage.success('已切换账号，请登录新账户')
    router.push('/login')
  } catch (e) {
    // 后端退出失败也强制清除前端状态，但可能残留会话，需要用户重新登录时处理
    userStore.logout()
    localStorage.removeItem('access_token')
    localStorage.removeItem('refresh_token')
    router.push('/login')
  } finally {
    switchLoading.value = false
  }
}

// 退出登录
async function handleLogout() {
  try {
    await ElMessageBox.confirm('确定要退出登录吗？', '退出确认', { type: 'warning' })
  } catch {
    return
  }
  logoutLoading.value = true
  try {
    const token = localStorage.getItem('access_token')
    if (token) {
      await request.post('/auth/logout', null, {
        headers: { Authorization: `Bearer ${token}` }
      })
    }
    // 无论后端是否成功，前端都清理本地状态
    userStore.logout()
    localStorage.removeItem('access_token')
    localStorage.removeItem('refresh_token')
    ElMessage.success('已退出登录')
    router.push('/login')
  } catch (e) {
    // 后端退出失败也强制清除本地状态
    userStore.logout()
    localStorage.removeItem('access_token')
    localStorage.removeItem('refresh_token')
    router.push('/login')
  } finally {
    logoutLoading.value = false
  }
}
</script>

<style scoped>
.user-center {
  padding: 16px;
  max-width: 800px;
}
.profile-card {
  margin-bottom: 16px;
}
.password-card {
  margin-bottom: 16px;
}
.logout-card {
  margin-bottom: 16px;
}
.account-actions {
  display: flex;
  gap: 12px;
}
.profile-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.force-change-alert {
  margin-bottom: 12px;
}
.wallet-card {
  margin-bottom: 16px;
}
.wallet-summary {
  display: flex;
  align-items: baseline;
  gap: 24px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}
.wallet-label { font-size: 13px; color: #94a3b8; margin-right: 8px; }
.wallet-value { font-size: 32px; font-weight: 700; color: #4f8cf7; }
.wallet-unit { font-size: 13px; color: #94a3b8; margin-left: 4px; }
.wallet-meta { display: flex; gap: 16px; font-size: 13px; color: #94a3b8; }
.wallet-tip { margin-bottom: 12px; }
.txn-in { color: #27ae60; }
.txn-out { color: #e67e22; }
</style>