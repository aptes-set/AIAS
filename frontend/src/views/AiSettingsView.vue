<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <button type="button" class="back-link" @click="$router.push('/settings')">
          <el-icon><ArrowLeft /></el-icon> 设置
        </button>
        <h1 class="page-title">AI 设置</h1>
        <p class="page-sub">配置模型 Provider、Base URL、模型与 API Key。</p>
      </div>
      <div class="page-head__actions">
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      </div>
    </header>

    <div class="ai-layout">
      <section class="surface surface-pad">
        <div class="section-head">
          <div>
            <h2 class="section-title">我的配置</h2>
            <p class="section-sub">默认配置用于 AI 扫描和报告分析；同一 provider 重复保存会覆盖。</p>
          </div>
        </div>

        <div v-if="loading" class="skeleton-list">
          <div v-for="i in 3" :key="i" class="skeleton-row"></div>
        </div>
        <div v-else-if="error" class="inline-error" role="alert" data-test="ai-error">
          <span>{{ error }}</span>
          <el-button link type="primary" @click="load">重试</el-button>
        </div>
        <div v-else-if="!configs.length" class="empty-state" data-test="ai-empty">
          <span class="empty-state__icon"><el-icon><Key /></el-icon></span>
          <p class="empty-state__title">还没有 AI 配置</p>
          <p class="empty-state__text">在右侧选择 provider，填入 Key 和模型后保存。</p>
        </div>
        <ul v-else-if="configs.length" class="config-list">
          <li v-for="config in configs" :key="config.id" class="config-row" data-test="ai-config-row">
            <div class="config-main">
              <span class="config-provider">{{ providerLabel(config.provider) }}</span>
              <span class="config-model mono">{{ config.model || '—' }}</span>
              <span class="config-mask mono">{{ maskKey() }}</span>
            </div>
            <div class="config-actions">
              <span v-if="config.isDefault === 1" class="tag tag--default">默认</span>
              <el-button v-else size="small" @click="makeDefault(config)">设为默认</el-button>
              <el-button size="small" text type="danger" @click="removeConfig(config)">删除</el-button>
            </div>
          </li>
        </ul>
      </section>

      <section class="surface surface-pad">
        <div class="section-head">
          <div>
            <h2 class="section-title">{{ editingId ? '编辑配置' : '新增配置' }}</h2>
            <p class="section-sub">保存后自动做一次连通性探测。</p>
          </div>
        </div>

        <el-form ref="formRef" :model="form" :rules="rules" label-position="top" data-test="ai-form">
          <el-form-item label="Provider" prop="provider">
            <el-select v-model="form.provider" style="width: 100%" @change="applyProviderHint">
              <el-option v-for="item in AI_PROVIDERS" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
          </el-form-item>

          <el-form-item label="Base URL" prop="baseUrl">
            <el-input v-model="form.baseUrl" :placeholder="hint.baseUrl" />
          </el-form-item>

          <el-form-item label="模型" prop="model">
            <el-input v-model="form.model" :placeholder="hint.model" />
          </el-form-item>

          <el-form-item label="API Key" prop="apiKey">
            <el-input
              v-model="form.apiKey"
              type="password"
              show-password
              autocomplete="new-password"
              :placeholder="keyPlaceholder"
            />
            <div class="field-help">保存后只显示掩码；留空表示不修改已保存的 Key。</div>
          </el-form-item>

          <el-form-item label="默认配置">
            <el-switch v-model="form.isDefault" active-text="设为当前默认" inactive-text="不设默认" />
          </el-form-item>

          <div v-if="testResult" class="notice" :class="{ 'notice--warn': !testOk }" data-test="ai-test-result">
            {{ testResult }}
          </div>

          <div class="form-actions">
            <el-button type="primary" :loading="saving" data-test="ai-save" @click="saveAndTest">保存并测试连通</el-button>
            <el-button @click="resetForm">清空</el-button>
          </div>
        </el-form>
      </section>
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ArrowLeft, Key, Refresh } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  AI_PROVIDERS,
  PROVIDER_HINTS,
  deleteAiConfig,
  listAiConfigs,
  listAiModels,
  providerLabel,
  saveAiConfig,
  setDefaultAiConfig
} from '@/api/aiConfig'

const configs = ref([])
const loading = ref(false)
const error = ref('')
const saving = ref(false)
const editingId = ref(null)
const testResult = ref('')
const testOk = ref(false)
const formRef = ref(null)

const form = reactive({
  provider: 'deepseek',
  baseUrl: '',
  model: '',
  apiKey: '',
  isDefault: true
})

const rules = {
  provider: [{ required: true, message: '请选择 provider', trigger: 'change' }],
  model: [{ required: true, message: '请输入模型名', trigger: 'blur' }]
}

const hint = computed(() => PROVIDER_HINTS[form.provider] || { baseUrl: '', model: '' })
const savedConfig = computed(() => configs.value.find((item) => item.provider === form.provider) || null)
const keyPlaceholder = computed(() =>
  savedConfig.value ? '已保存（掩码 ••••••••），留空表示不修改' : '粘贴 provider 的 API Key'
)

function maskKey() {
  // 后端从不下发 apiKey / apiKeyEnc，前端只能显示固定掩码，长度不泄露真实 Key
  return '••••••••'
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await listAiConfigs()
    configs.value = Array.isArray(res?.data) ? res.data : []
  } catch (e) {
    configs.value = []
    error.value = e?.message || 'AI 配置加载失败'
  } finally {
    loading.value = false
  }
}

function applyProviderHint() {
  const preset = PROVIDER_HINTS[form.provider] || {}
  const existing = configs.value.find((item) => item.provider === form.provider)
  if (existing) {
    editingId.value = existing.id
    form.baseUrl = existing.baseUrl || preset.baseUrl || ''
    form.model = existing.model || preset.model || ''
  } else {
    editingId.value = null
    form.baseUrl = form.baseUrl || preset.baseUrl || ''
    form.model = form.model || preset.model || ''
  }
  form.apiKey = ''
  testResult.value = ''
}

function resetForm() {
  editingId.value = null
  form.provider = 'deepseek'
  form.baseUrl = PROVIDER_HINTS.deepseek.baseUrl
  form.model = PROVIDER_HINTS.deepseek.model
  form.apiKey = ''
  form.isDefault = true
  testResult.value = ''
  testOk.value = false
}

async function saveAndTest() {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return

  if (!form.apiKey.trim() && !savedConfig.value) {
    testResult.value = '首次配置必须填写 API Key。'
    testOk.value = false
    return
  }

  saving.value = true
  testResult.value = ''
  try {
    const res = await saveAiConfig({
      provider: form.provider,
      apiKey: form.apiKey.trim() || undefined,
      baseUrl: form.baseUrl.trim(),
      model: form.model.trim(),
      enabled: 1,
      isDefault: form.isDefault ? 1 : 0
    })
    editingId.value = res?.data?.id ?? editingId.value
    form.apiKey = ''
    ElMessage.success('配置已保存')
    await load()
    await testConnection()
  } catch (e) {
    ElMessage.error(e?.message || '保存失败')
  } finally {
    saving.value = false
  }
}

async function testConnection() {
  try {
    const res = await listAiModels({ silent: true })
    const models = Array.isArray(res?.data) ? res.data : []
    testOk.value = true
    testResult.value = `连通正常：AI 网关已响应，可选模型 ${models.length} 个。`
  } catch (e) {
    testOk.value = false
    testResult.value = `连通失败：${e?.message || 'AI 网关不可达'}。配置已保存，可稍后重试。`
  }
}

async function makeDefault(config) {
  try {
    await setDefaultAiConfig(config.id)
    ElMessage.success('已设为默认')
    await load()
  } catch (e) {
    ElMessage.error(e?.message || '设置默认失败')
  }
}

async function removeConfig(config) {
  try {
    await deleteAiConfig(config.id)
    ElMessage.success('配置已删除')
    if (editingId.value === config.id) resetForm()
    await load()
  } catch (e) {
    ElMessage.error(e?.message || '删除失败')
  }
}

onMounted(async () => {
  await load()
  applyProviderHint()
})
</script>

<style scoped>
.back-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-bottom: 8px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--text-2);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.ai-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 420px);
  gap: 16px;
  align-items: start;
}
.config-list { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
.config-row {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 58px;
  padding: 10px 4px;
  border-bottom: 1px solid var(--line);
}
.config-main { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.config-provider { color: var(--text); font-size: 13.5px; font-weight: 550; }
.config-model { color: var(--text-2); font-size: 11.5px; }
.config-mask { color: var(--text-3); font-size: 11px; }
.config-actions { margin-left: auto; display: flex; align-items: center; gap: 8px; }
.tag { padding: 2px 8px; border-radius: 6px; font-size: 11px; font-weight: 600; }
.tag--default { background: var(--blue-soft); color: var(--blue); }
.field-help { margin-top: 5px; color: var(--text-3); font-size: 11.5px; }
.form-actions { display: flex; gap: 8px; margin-top: 6px; }
.notice {
  padding: 10px 12px;
  margin-bottom: 14px;
  border: 1px solid rgba(0, 113, 227, 0.2);
  border-radius: 8px;
  background: var(--blue-soft);
  color: var(--text);
  font-size: 12.5px;
  line-height: 1.6;
}
.notice--warn {
  border-color: rgba(178, 80, 0, 0.24);
  background: rgba(178, 80, 0, 0.06);
  color: var(--orange);
}

.inline-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 12px;
  margin-bottom: 12px;
  border: 1px solid rgba(215, 0, 21, 0.18);
  border-radius: 8px;
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12.5px;
}
.skeleton-list { display: flex; flex-direction: column; gap: 10px; }
.skeleton-row { height: 52px; border-radius: 8px; background: var(--fill); animation: pulse 1.4s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.55; } }
@media (max-width: 1100px) {
  .ai-layout { grid-template-columns: 1fr; }
}
</style>
