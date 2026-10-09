<template>
  <div class="ai-assistant">
    <el-card shadow="never" class="chat-card">
      <template #header>
        <div class="chat-header">
          <span>AI 安全助手</span>
          <div class="header-actions">
            <el-tag type="success" effect="dark" size="small">RAG 知识库问答</el-tag>
            <!-- 商业化：AI 模型选择 + 积分余额 -->
            <el-select v-model="selectedModel" size="small" style="width: 200px"
                       placeholder="选择 AI 模型" @change="onModelChange">
              <el-option v-for="m in aiModels" :key="m.model"
                         :value="m.model"
                         :label="`${m.displayName}（${m.price}/千token）`"
                         :disabled="!m.enabled" />
            </el-select>
            <el-tag size="small" :type="balance > 0 ? 'primary' : 'danger'" effect="plain">
              积分：{{ balance }}
            </el-tag>
            <el-button link type="danger" @click="clearChat">清空对话</el-button>
          </div>
        </div>
      </template>

      <div class="chat-body" ref="chatBodyRef">
        <div v-for="(msg, index) in messages" :key="index" class="msg-row" :class="msg.role">
          <div class="msg-bubble">
            <div class="msg-content">{{ msg.content }}</div>
            <div v-if="msg.billing" class="msg-billing">
              <el-tag size="small" type="warning" effect="plain">
                本次消耗 {{ msg.billing.creditsCharged }} 积分
                （{{ msg.billing.model }}：{{ msg.billing.inputTokens }}+{{ msg.billing.outputTokens }} tokens）
              </el-tag>
            </div>
            <div v-if="msg.sources && msg.sources.length" class="msg-sources">
              <span class="sources-label">知识库来源：</span>
              <el-tag v-for="src in msg.sources" :key="src" size="small" type="info">{{ src }}</el-tag>
            </div>
          </div>
        </div>
        <div v-if="loading" class="msg-row assistant">
          <div class="msg-bubble">正在检索知识库并生成回答...</div>
        </div>
      </div>

      <div class="chat-input">
        <el-input
            v-model="inputText"
            type="textarea"
            :rows="3"
            placeholder="输入安全问题，例如：什么是SQL注入？如何防范越权访问？"
            @keydown.enter.prevent="sendMessage"
        />
        <el-button type="primary" :loading="loading" @click="sendMessage">发送</el-button>
      </div>
    </el-card>

    <!-- 五维一体多维分析（模块六 6.2）：开发者思维 / 心理学画像 / 数据流推理 -->
    <el-card shadow="never" class="analysis-card">
      <template #header>
        <div class="chat-header">
          <span>多维研判分析</span>
          <el-tag type="warning" effect="dark" size="small">五维一体</el-tag>
        </div>
      </template>
      <el-collapse v-model="activePanels">
        <el-collapse-item title="开发者思维匹配（模块一）" name="devMindset">
          <DevMindsetPanel />
        </el-collapse-item>
        <el-collapse-item title="开发者心理学画像（模块四）" name="psychology">
          <PsychologyPanel />
        </el-collapse-item>
        <el-collapse-item title="AI 黑盒数据流推理（模块三）" name="dataflow">
          <DataflowPanel />
        </el-collapse-item>
      </el-collapse>
    </el-card>
    <!-- 扫描任务分析历史（模块六闭环）：最近扫描任务自动产生的五维分析摘要，点击漏洞跳转详情 -->
    <el-card shadow="never" class="history-card">
      <template #header>
        <div class="chat-header">
          <span>扫描任务分析历史</span>
          <div class="header-actions">
            <el-tag type="primary" effect="dark" size="small">AI 自动研判</el-tag>
            <el-button link :loading="historyLoading" @click="fetchHistory">刷新</el-button>
          </div>
        </div>
      </template>
      <div v-loading="historyLoading">
        <el-table :data="scanHistory" size="small" empty-text="暂无扫描任务分析记录（创建授权渗透任务后自动产生）">
          <el-table-column prop="taskName" label="任务" min-width="140" show-overflow-tooltip />
          <el-table-column prop="target" label="目标" min-width="140" show-overflow-tooltip />
          <el-table-column prop="createTime" label="时间" width="165" />
          <el-table-column label="五维分析摘要" min-width="340">
            <template #default="{ row }">
              <div class="history-tags">
                <el-tag v-if="row.aiSummary.devMindset" size="small" type="warning" effect="plain">
                  开发者思维：{{ (row.aiSummary.devMindset.predictedVulnTypes || []).join('、') || '无预判' }}
                </el-tag>
                <el-tag v-if="row.aiSummary.psychology" size="small" type="warning" effect="plain">
                  心理学画像：置信度 {{ Math.round((row.aiSummary.psychology.profileConfidence || 0) * 100) }}%
                </el-tag>
                <el-tag v-if="row.aiSummary.dataflow" size="small" type="danger" effect="plain">
                  数据流发现：{{ row.aiSummary.dataflow.findingCount ?? 0 }} 条
                </el-tag>
                <el-tag v-if="row.aiSummary.blackbox" size="small" type="danger" effect="plain">
                  黑盒测试：{{ row.aiSummary.blackbox.confirmedFindings ?? 0 }}/{{ row.aiSummary.blackbox.suggestionsTotal ?? 0 }} 确认
                </el-tag>
                <el-tag v-if="row.aiSummary.fusion" size="small" effect="dark" :type="fusionTagType(row.aiSummary.fusion.riskLevel)">
                  证据融合：{{ Math.round((row.aiSummary.fusion.fusedScore || 0) * 100) }}%（{{ fusionLabel(row.aiSummary.fusion.riskLevel) }}）
                </el-tag>
                <el-tag v-if="!Object.keys(row.aiSummary || {}).length" size="small" type="info" effect="plain">未产生 AI 分析</el-tag>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="关联漏洞" width="160" fixed="right">
            <template #default="{ row }">
              <template v-if="(row.vulnIds || []).length">
                <el-button
                    v-for="vid in row.vulnIds.slice(0, 3)" :key="vid"
                    link type="primary" size="small" @click="goVulnDetail(vid)">
                  漏洞 #{{ vid }}
                </el-button>
                <span v-if="row.vulnIds.length > 3" class="more-vulns">等 {{ row.vulnIds.length }} 条</span>
              </template>
              <span v-else class="more-vulns">无</span>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { ref, nextTick, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import request from '@/utils/request'
import { fetchAiModels, estimateCredits } from '@/api/aiSaas'
import DevMindsetPanel from '@/components/DevMindsetPanel.vue'
import PsychologyPanel from '@/components/PsychologyPanel.vue'
import DataflowPanel from '@/components/DataflowPanel.vue'

const router = useRouter()

// ===== 商业化：模型选择与余额 =====
const aiModels = ref([])
const selectedModel = ref('')
const balance = ref(0)

async function fetchModels() {
  try {
    const res = await fetchAiModels()
    if (res.code === 200 && res.data) {
      aiModels.value = (res.data.models || []).map(m => ({
        provider: m.provider,
        model: m.model,
        displayName: m.displayName || m.model,
        price: m.price,
        enabled: m.status === 'enabled'
      }))
      balance.value = res.data.balance ?? 0
      if (!selectedModel.value && aiModels.value.length) {
        selectedModel.value = aiModels.value[0].model
      }
    }
  } catch (e) { /* 模型目录拉取失败不阻塞聊天（走后端默认模型） */ }
}

function onModelChange(model) {
  const m = aiModels.value.find(x => x.model === model)
  if (m) {
    // 预计消耗：按经验 2 千 token/次估算（实际以后端真实计量扣费为准）
    const est = estimateCredits(m.price)
    ElMessageInfo(`已选择 ${m.displayName}，预计每次分析消耗约 ${est} 积分（实际按真实 token 计量）`)
  }
}

function ElMessageInfo(msg) {
  import('element-plus').then(({ ElMessage }) => ElMessage.info(msg))
}

const messages = ref([
  { role: 'assistant', content: '您好，我是 Sentinel-X AI 安全助手。基于平台安全知识库为您解答 Web 安全、业务逻辑漏洞与修复方案相关问题。' }
])
const inputText = ref('')
const loading = ref(false)
const chatBodyRef = ref(null)
// 多维分析折叠面板默认收起，展开即用（懒渲染）
const activePanels = ref([])

onMounted(() => {
  scrollToBottom()
})

function scrollToBottom() {
  nextTick(() => {
    if (chatBodyRef.value) {
      chatBodyRef.value.scrollTop = chatBodyRef.value.scrollHeight
    }
  })
}

async function sendMessage() {
  const content = inputText.value.trim()
  if (!content || loading.value) return

  // 携带最近 10 条历史（不含本次提问），供后端多轮上下文
  const history = messages.value.slice(-10).map(m => ({ role: m.role, content: m.content }))

  messages.value.push({ role: 'user', content })
  inputText.value = ''
  scrollToBottom()

  loading.value = true
  try {
    // 后端代理：/api/ai/chat → AI 中台 /api/v1/chat（RAG 检索 + LLM 生成）
    // 商业化：携带所选模型；响应 billing 字段含本次真实扣费与余额
    const payload = { question: content, history }
    const selected = aiModels.value.find(m => m.model === selectedModel.value)
    if (selected) {
      payload.provider = selected.provider
      payload.model = selected.model
    }
    const res = await request.post('/ai/chat', payload)
    if (res.code === 200 && res.data) {
      const sources = (res.data.sources || [])
        .map(s => (typeof s === 'string' ? s : s.title || s.source))
        .filter(Boolean)
      const billing = res.data.billing
      if (billing) {
        balance.value = billing.balance ?? balance.value
      }
      messages.value.push({
        role: 'assistant',
        content: res.data.answer || '（无内容）',
        sources,
        fallback: res.data.fallback,
        billing
      })
    } else {
      messages.value.push({ role: 'assistant', content: 'AI 服务返回异常，请稍后重试。' })
    }
  } catch (e) {
    // 拦截器已提示错误，这里给出对话内的友好反馈
    messages.value.push({ role: 'assistant', content: 'AI 服务暂时不可用，请稍后重试或联系管理员。' })
  } finally {
    loading.value = false
    scrollToBottom()
  }
}

function clearChat() {
  messages.value = [
    { role: 'assistant', content: '您好，我是 Sentinel-X AI 安全助手。基于平台安全知识库为您解答 Web 安全、业务逻辑漏洞与修复方案相关问题。' }
  ]
}

// ===== 扫描任务分析历史（模块六）：最近任务的五维自动分析摘要 =====
const scanHistory = ref([])
const historyLoading = ref(false)

async function fetchHistory() {
  historyLoading.value = true
  try {
    const res = await request.get('/scan-tasks/ai-analysis/recent', { params: { limit: 10 } })
    if (res.code === 200) {
      scanHistory.value = res.data || []
    }
  } finally {
    historyLoading.value = false
  }
}

function fusionLabel(level) {
  return { high: '高风险', medium: '中风险', low: '低风险', info: '信息' }[level] || level || '未知'
}

function fusionTagType(level) {
  return level === 'high' ? 'danger' : level === 'medium' ? 'warning' : 'info'
}

// 点击漏洞跳转漏洞详情（Vulnerability.vue 读取 ?vulnId= 自动打开详情弹窗）
function goVulnDetail(vulnId) {
  router.push({ path: '/vulns', query: { vulnId: String(vulnId) } })
}

onMounted(fetchHistory)
onMounted(fetchModels)
</script>

<style scoped>
.ai-assistant { padding: 16px; display: flex; flex-direction: column; gap: 16px; }
.chat-card { display: flex; flex-direction: column; }
.analysis-card :deep(.el-collapse-item__content) { max-height: 70vh; overflow-y: auto; }
.chat-header { display: flex; justify-content: space-between; align-items: center; }
.header-actions { display: flex; align-items: center; gap: 10px; }
.chat-body { flex: 1; overflow-y: auto; padding: 10px 0; }
.msg-row { display: flex; margin-bottom: 12px; }
.msg-row.user { justify-content: flex-end; }
.msg-row.assistant { justify-content: flex-start; }
.msg-bubble {
  max-width: 70%;
  padding: 10px 14px;
  border-radius: 8px;
  line-height: 1.6;
}
.user .msg-bubble {
  background: linear-gradient(135deg, #4f8cf7, #6366f1);
  color: #fff;
  border: none;
  box-shadow: 0 4px 15px rgba(79, 140, 247, 0.3);
}
.assistant .msg-bubble {
  background: rgba(255, 255, 255, 0.06);
  color: #e2e8f0;
  border: 1px solid rgba(255, 255, 255, 0.08);
}
.msg-sources { margin-top: 6px; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.msg-billing { margin-top: 6px; }
.sources-label { font-size: 12px; color: #94a3b8; }
.chat-input { display: flex; gap: 10px; margin-top: 10px; }
.chat-input .el-textarea { flex: 1; }
.history-card :deep(.el-table) { width: 100%; }
.history-tags { display: flex; flex-wrap: wrap; gap: 6px; }
.more-vulns { font-size: 12px; color: #94a3b8; }
</style>
