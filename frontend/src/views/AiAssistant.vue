<template>
  <div class="ai-assistant">
    <el-card shadow="never" class="chat-card">
      <template #header>
        <div class="chat-header">
          <span>AI 安全助手</span>
          <div class="header-actions">
            <el-tag type="success" effect="dark" size="small">BYOK 模型</el-tag>
            <el-select v-model="selectedModel" size="small" style="width: 240px"
                       placeholder="选择 AI 模型" @change="onModelChange">
              <el-option v-for="m in aiModels" :key="m.key"
                         :value="m.key"
                         :label="m.displayName" />
            </el-select>
            <el-button link @click="$router.push('/ai-settings')">AI 设置</el-button>
            <el-button link type="danger" @click="clearChat">清空对话</el-button>
          </div>
        </div>
      </template>

      <div v-if="!aiModels.length && !loadingModels" class="empty-tip">
        <el-alert type="warning" :closable="false" show-icon>
          <template #title>
            你还没有配置 AI 模型。请先到
            <el-link type="primary" @click="$router.push('/ai-settings')">AI 设置</el-link>
            添加你自己的 API Key（自带 Key，费用由你自行承担）。
          </template>
        </el-alert>
      </div>

      <div class="chat-body" ref="chatBodyRef">
        <div v-for="(msg, index) in messages" :key="index" class="msg-row" :class="msg.role">
          <div class="msg-bubble">
            <div v-if="msg.role === 'assistant'" class="msg-content md-body"
                 v-html="renderMarkdown(msg.content)"></div>
            <div v-else class="msg-content">{{ msg.content }}</div>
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
            placeholder="输入安全问题，例如：什么是 SQL 注入？如何防范越权访问？"
            @keydown.enter.prevent="sendMessage"
        />
        <el-button type="primary" :loading="loading" @click="sendMessage"
                   :disabled="!aiModels.length">发送</el-button>
      </div>
    </el-card>

    <!-- 五维一体多维分析 -->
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
  </div>
</template>

<script setup>
import { ref, nextTick, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import request from '@/utils/request'
import { listUserAiConfigs } from '@/api/userAiConfig'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import DevMindsetPanel from '@/components/DevMindsetPanel.vue'
import PsychologyPanel from '@/components/PsychologyPanel.vue'
import DataflowPanel from '@/components/DataflowPanel.vue'

const router = useRouter()

// ===== BYOK 模型列表（从用户自己的配置读） =====
const aiModels = ref([])
const selectedModel = ref('')
const loadingModels = ref(false)

async function loadMyModels() {
  loadingModels.value = true
  try {
    const res = await listUserAiConfigs()
    const list = (res.data || []).filter(c => c.enabled === 1)
    aiModels.value = list.map(c => ({
      key: `${c.provider}::${c.model}`,
      provider: c.provider,
      model: c.model,
      displayName: `${c.provider} / ${c.model}${c.isDefault === 1 ? '（默认）' : ''}`,
      isDefault: c.isDefault === 1
    }))
    // 默认选中：isDefault 优先，其次第一条
    const def = aiModels.value.find(m => m.isDefault) || aiModels.value[0]
    selectedModel.value = def ? def.key : ''
  } catch (e) {
    ElMessage.error('加载 AI 模型配置失败，请先到「AI 设置」配置')
  } finally {
    loadingModels.value = false
  }
}

function onModelChange() { /* 切换即生效，无需额外提示 */ }

// ===== 聊天 =====
const messages = ref([
  { role: 'assistant', content: '您好，我是 Sentinel-X AI 安全助手。基于你的 BYOK 模型回答 Web 安全、业务逻辑漏洞与修复方案相关问题。' }
])
const inputText = ref('')
const loading = ref(false)
const chatBodyRef = ref(null)
const activePanels = ref([])

onMounted(() => {
  loadMyModels()
  scrollToBottom()
})

function scrollToBottom() {
  nextTick(() => {
    if (chatBodyRef.value) chatBodyRef.value.scrollTop = chatBodyRef.value.scrollHeight
  })
}

async function sendMessage() {
  const content = inputText.value.trim()
  if (!content || loading.value) return
  if (!aiModels.value.length) {
    ElMessage.warning('请先到「AI 设置」配置 API Key')
    return
  }

  const history = messages.value.slice(-10).map(m => ({ role: m.role, content: m.content }))
  messages.value.push({ role: 'user', content })
  inputText.value = ''
  scrollToBottom()

  loading.value = true
  try {
    const selected = aiModels.value.find(m => m.key === selectedModel.value)
    const payload = { question: content, history }
    if (selected) {
      payload.provider = selected.provider
      payload.model = selected.model
    }
    const res = await request.post('/ai/chat', payload)
    if (res.code === 200 && res.data) {
      const sources = (res.data.sources || [])
        .map(s => (typeof s === 'string' ? s : s.title || s.source))
        .filter(Boolean)
      messages.value.push({
        role: 'assistant',
        content: res.data.answer || '（无内容）',
        sources,
        fallback: res.data.fallback
      })
    } else {
      messages.value.push({ role: 'assistant', content: 'AI 服务返回异常，请稍后重试。' })
    }
  } catch (e) {
    messages.value.push({ role: 'assistant', content: 'AI 服务暂时不可用，请检查「AI 设置」里的 Key 是否正确。' })
  } finally {
    loading.value = false
    scrollToBottom()
  }
}

function clearChat() {
  messages.value = [
    { role: 'assistant', content: '您好，我是 Sentinel-X AI 安全助手。基于你的 BYOK 模型回答问题。' }
  ]
}

// ===== Markdown 渲染（marked + DOMPurify，防 XSS） =====
function renderMarkdown(text) {
  if (!text) return ''
  try {
    const html = marked.parse(String(text), { breaks: true, gfm: true })
    return DOMPurify.sanitize(html)
  } catch (e) {
    return String(text)
  }
}
</script>

<style scoped>
.ai-assistant { padding: 16px; }
.chat-card { margin-bottom: 16px; }
.chat-header { display: flex; justify-content: space-between; align-items: center; }
.header-actions { display: flex; align-items: center; gap: 12px; }
.empty-tip { margin-bottom: 16px; }
.chat-body {
  min-height: 300px;
  max-height: 600px;
  overflow-y: auto;
  padding: 8px;
  background: #0b0f1a;
  border-radius: 6px;
}
.msg-row { display: flex; margin-bottom: 12px; }
.msg-row.user { justify-content: flex-end; }
.msg-row.assistant { justify-content: flex-start; }
.msg-bubble {
  max-width: 80%;
  padding: 10px 14px;
  border-radius: 8px;
  background: rgba(30, 41, 59, 0.9);
  color: #e2e8f0;
}
.msg-row.user .msg-bubble { background: rgba(79, 140, 247, 0.25); }
.msg-content { white-space: pre-wrap; word-break: break-word; line-height: 1.6; }
/* Markdown 渲染后的样式（v-html 注入，需穿透 scoped） */
.md-body :deep(h1), .md-body :deep(h2), .md-body :deep(h3), .md-body :deep(h4) {
  margin: 12px 0 6px;
  color: #93c5fd;
}
.md-body :deep(p) { margin: 6px 0; }
.md-body :deep(code) {
  background: rgba(15, 23, 42, 0.8);
  padding: 2px 6px;
  border-radius: 3px;
  font-family: Consolas, Monaco, monospace;
  font-size: 13px;
}
.md-body :deep(pre) {
  background: rgba(15, 23, 42, 0.9);
  padding: 10px;
  border-radius: 4px;
  overflow-x: auto;
}
.md-body :deep(pre code) { background: transparent; padding: 0; }
.md-body :deep(ul), .md-body :deep(ol) { margin: 6px 0 6px 20px; }
.md-body :deep(table) {
  border-collapse: collapse;
  margin: 8px 0;
  font-size: 13px;
}
.md-body :deep(th), .md-body :deep(td) {
  border: 1px solid rgba(148, 163, 184, 0.3);
  padding: 6px 10px;
}
.md-body :deep(blockquote) {
  border-left: 3px solid #4f8cf7;
  padding-left: 12px;
  margin: 8px 0;
  color: #94a3b8;
}
.msg-sources { margin-top: 8px; display: flex; flex-wrap: wrap; gap: 4px; align-items: center; }
.sources-label { font-size: 12px; color: #94a3b8; }
.chat-input { display: flex; gap: 8px; align-items: flex-end; margin-top: 12px; }
.chat-input .el-input { flex: 1; }
.analysis-card { margin-top: 16px; }
</style>
