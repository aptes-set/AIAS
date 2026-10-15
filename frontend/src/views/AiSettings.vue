<template>
  <div class="ai-settings-page">
    <el-card shadow="never" class="toolbar-card">
      <div class="toolbar">
        <div class="left">
          <span class="toolbar-label">AI 设置</span>
          <el-tag type="info">自带 API Key（BYOK），费用由你自己承担</el-tag>
        </div>
        <div class="right">
          <el-button type="primary" @click="openEdit(null)">新增配置</el-button>
          <el-button @click="loadConfigs">刷新</el-button>
        </div>
      </div>
    </el-card>

    <el-alert type="info" :closable="false" style="margin-bottom: 16px">
      <template #title>
        提示：API Key 加密存储于本平台数据库，仅在你发起 AI 请求时解密转发。
        建议定期更换；如怀疑泄露请立即删除本平台配置并到原厂商后台吊销。
      </template>
    </el-alert>

    <el-card shadow="never" class="table-card">
      <el-table :data="configs" v-loading="loading" border stripe>
        <el-table-column prop="provider" label="Provider" width="130">
          <template #default="{ row }">
            <el-tag>{{ row.provider }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="model" label="模型" width="200" />
        <el-table-column prop="baseUrl" label="Base URL" min-width="220" show-overflow-tooltip>
          <template #default="{ row }">
            {{ row.baseUrl || '（使用 provider 默认）' }}
          </template>
        </el-table-column>
        <el-table-column prop="enabled" label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="row.enabled === 1 ? 'success' : 'info'">
              {{ row.enabled === 1 ? '启用' : '停用' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="isDefault" label="默认" width="80">
          <template #default="{ row }">
            <el-tag v-if="row.isDefault === 1" type="warning">默认</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="updateTime" label="更新时间" width="180" />
        <el-table-column label="操作" width="260" fixed="right">
          <template #default="{ row }">
            <el-button size="small" @click="openEdit(row)">编辑</el-button>
            <el-button size="small" type="warning" :disabled="row.isDefault === 1"
                       @click="handleSetDefault(row)">设为默认</el-button>
            <el-button size="small" type="danger" @click="handleDelete(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="editVisible" :title="editForm.id ? '编辑配置' : '新增配置'" width="560px">
      <el-form :model="editForm" label-width="120px">
        <el-form-item label="Provider" required>
          <el-select v-model="editForm.provider" style="width: 100%" @change="onProviderChange">
            <el-option v-for="p in providerOptions" :key="p.value"
                       :value="p.value" :label="p.label" />
          </el-select>
        </el-form-item>
        <el-form-item label="API Key" :required="!editForm.id">
          <el-input v-model="editForm.apiKey" type="password" show-password
                    :placeholder="editForm.id ? '留空则不修改' : 'sk-xxx（请粘贴你从原厂商申请的 Key）'" />
        </el-form-item>
        <el-form-item label="Base URL">
          <el-input v-model="editForm.baseUrl"
                    :placeholder="'留空则用 provider 默认（' + defaultBaseUrl + '）'" />
        </el-form-item>
        <el-form-item label="模型" required>
          <el-input v-model="editForm.model" :placeholder="'如 ' + defaultModel" />
        </el-form-item>
        <el-form-item label="启用">
          <el-switch v-model="editForm.enabledBool" />
        </el-form-item>
        <el-form-item label="设为默认">
          <el-switch v-model="editForm.isDefaultBool" />
          <span class="hint">默认配置会自动用于所有未指定 provider 的 AI 接口</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="handleSave">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  listUserAiConfigs, saveUserAiConfig, deleteUserAiConfig, setDefaultUserAiConfig
} from '@/api/userAiConfig'

const providerOptions = [
  { value: 'deepseek', label: 'DeepSeek', baseUrl: 'https://api.deepseek.com/v1', model: 'deepseek-chat' },
  { value: 'openai',   label: 'OpenAI',   baseUrl: 'https://api.openai.com/v1',   model: 'gpt-4o-mini' },
  { value: 'qwen',     label: '通义千问', baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus' },
  { value: 'claude',   label: 'Claude',   baseUrl: 'https://api.anthropic.com/v1', model: 'claude-3-5-sonnet-latest' },
  { value: 'local',    label: '本地模型', baseUrl: 'http://localhost:11434/v1',  model: 'local-llm' }
]

const loading = ref(false)
const configs = ref([])
const editVisible = ref(false)
const saving = ref(false)
const editForm = reactive({
  id: null, provider: 'deepseek', apiKey: '', baseUrl: '', model: 'deepseek-chat',
  enabledBool: true, isDefaultBool: false
})

const defaultBaseUrl = computed(() => providerOptions.find(p => p.value === editForm.provider)?.baseUrl || '')
const defaultModel = computed(() => providerOptions.find(p => p.value === editForm.provider)?.model || '')

async function loadConfigs() {
  loading.value = true
  try {
    const res = await listUserAiConfigs()
    configs.value = res.data || []
  } catch (e) {
    ElMessage.error('加载失败')
  } finally {
    loading.value = false
  }
}

function openEdit(row) {
  if (row) {
    editForm.id = row.id
    editForm.provider = row.provider
    editForm.apiKey = ''
    editForm.baseUrl = row.baseUrl || ''
    editForm.model = row.model
    editForm.enabledBool = row.enabled === 1
    editForm.isDefaultBool = row.isDefault === 1
  } else {
    editForm.id = null
    editForm.provider = 'deepseek'
    editForm.apiKey = ''
    editForm.baseUrl = ''
    editForm.model = 'deepseek-chat'
    editForm.enabledBool = true
    editForm.isDefaultBool = false
  }
  editVisible.value = true
}

function onProviderChange(v) {
  const p = providerOptions.find(x => x.value === v)
  if (p) {
    editForm.baseUrl = ''
    editForm.model = p.model
  }
}

async function handleSave() {
  if (!editForm.provider || !editForm.model) {
    ElMessage.warning('Provider 和模型必填')
    return
  }
  if (!editForm.id && !editForm.apiKey) {
    ElMessage.warning('首次配置必须提供 API Key')
    return
  }
  saving.value = true
  try {
    await saveUserAiConfig({
      id: editForm.id,
      provider: editForm.provider,
      apiKey: editForm.apiKey,
      baseUrl: editForm.baseUrl || null,
      model: editForm.model,
      enabled: editForm.enabledBool ? 1 : 0,
      isDefault: editForm.isDefaultBool ? 1 : 0
    })
    ElMessage.success('保存成功')
    editVisible.value = false
    loadConfigs()
  } catch (e) {
    ElMessage.error('保存失败')
  } finally {
    saving.value = false
  }
}

async function handleSetDefault(row) {
  try {
    await setDefaultUserAiConfig(row.id)
    ElMessage.success('已设为默认')
    loadConfigs()
  } catch (e) {
    ElMessage.error('操作失败')
  }
}

async function handleDelete(row) {
  try {
    await ElMessageBox.confirm(`确认删除「${row.provider}」配置？`, '提示', { type: 'warning' })
  } catch { return }
  try {
    await deleteUserAiConfig(row.id)
    ElMessage.success('删除成功')
    loadConfigs()
  } catch (e) {
    ElMessage.error('删除失败')
  }
}

onMounted(loadConfigs)
</script>

<style scoped>
.ai-settings-page { padding: 16px; }
.toolbar-card { margin-bottom: 16px; }
.toolbar { display: flex; justify-content: space-between; align-items: center; }
.toolbar .left { display: flex; align-items: center; gap: 12px; }
.toolbar .right { display: flex; gap: 8px; }
.toolbar-label { font-weight: 600; font-size: 16px; }
.hint { color: #94a3b8; font-size: 12px; margin-left: 8px; }
</style>
