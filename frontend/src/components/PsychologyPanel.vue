<template>
  <!-- 心理学画像面板（模块四）：先理论后代码，从代码风格推测开发者画像并预判漏洞 -->
  <div class="psych-panel">
    <el-form v-if="!readonly" label-width="90px" size="small">
      <el-form-item label="代码片段">
        <el-input v-model="snippetsText" type="textarea" :rows="8"
                  placeholder="粘贴人工代码片段（JS/Python/Java）。多个片段用单独一行 ----- 分隔。AI 会先剔除 AI 生成代码再提取心理学信号" />
      </el-form-item>
      <el-form-item label="仓库元数据">
        <el-input v-model="metadataText" type="textarea" :rows="3"
                  placeholder='JSON，如 {"commit_frequency": 12, "test_ratio": 0.05, "hotfix_ratio": 0.3, "comment_density": 0.08}' />
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="loading" @click="handleAnalyze">推测开发者画像</el-button>
      </el-form-item>
    </el-form>

    <!-- AI 代码检测（模块四 4.2，单片段） -->
    <template v-if="!readonly">
    <el-divider content-position="left">AI 生成代码检测</el-divider>
    <div class="aicheck-row">
      <el-input v-model="aiCheckText" type="textarea" :rows="3" placeholder="粘贴单个代码片段，检测是否为 AI 生成" />
      <el-button type="warning" plain :loading="aiCheckLoading" class="aicheck-btn" @click="handleDetectAiCode">检测</el-button>
    </div>
    <div v-if="aiCheckResult" class="aicheck-result">
      <el-tag :type="aiCheckResult.is_ai_generated ? 'danger' : 'success'" effect="dark" size="small">
        {{ aiCheckResult.is_ai_generated ? '疑似 AI 生成' : '疑似人工代码' }}
      </el-tag>
      <span class="aicheck-conf">置信度 {{ Math.round((aiCheckResult.confidence || 0) * 100) }}%</span>
      <el-tag v-for="e in aiCheckResult.evidence || []" :key="e.signal" size="small" type="info" class="sig-tag">
        {{ e.signal }} {{ Math.round((e.score || 0) * 100) }}%
      </el-tag>
    </div>

    </template>

    <!-- 画像结果（扫描任务自动画像优先，人工重新分析后覆盖） -->
    <template v-if="activeResult">
      <el-divider content-position="left">
        {{ resultSource === 'auto' ? '自动推测的开发者画像' : '开发者画像' }}（置信度 {{ Math.round((activeResult.profile_confidence || 0) * 100) }}%）
      </el-divider>
      <div v-if="resultSource === 'auto'" class="auto-hint">
        以下画像由扫描任务自动推测（引擎收集页面内联脚本后调用 AI 中台），人工可粘贴代码片段重新分析覆盖。
      </div>
      <div class="profile-grid">
        <div class="profile-card" v-if="profile.big_five">
          <div class="profile-title">大五人格</div>
          <div v-for="(v, k) in profile.big_five" :key="k" class="trait-row">
            <span class="trait-name">{{ bigFiveLabel(k) }}</span>
            <el-progress :percentage="Math.round(v * 100)" :stroke-width="8" :color="traitColor(v)" class="trait-bar" />
          </div>
        </div>
        <div class="profile-card" v-if="profile.cognitive_style || profile.achievement_motivation">
          <div class="profile-title">认知与动机</div>
          <div v-for="(v, k) in profile.cognitive_style || {}" :key="'c' + k" class="trait-row">
            <span class="trait-name">{{ cognitiveLabel(k) }}</span>
            <el-progress :percentage="Math.round(v * 100)" :stroke-width="8" :color="traitColor(v)" class="trait-bar" />
          </div>
          <div v-for="(v, k) in profile.achievement_motivation || {}" :key="'a' + k" class="trait-row">
            <span class="trait-name">{{ motivationLabel(k) }}</span>
            <el-progress :percentage="Math.round(v * 100)" :stroke-width="8" :color="traitColor(v)" class="trait-bar" />
          </div>
        </div>
        <div class="profile-card">
          <div class="profile-title">压力与效能</div>
          <div v-if="profile.time_pressure_estimate !== undefined" class="trait-row">
            <span class="trait-name">时间压力</span>
            <el-progress :percentage="Math.round(profile.time_pressure_estimate * 100)" :stroke-width="8" :color="traitColor(profile.time_pressure_estimate)" class="trait-bar" />
          </div>
          <div v-if="profile.self_efficacy !== undefined" class="trait-row">
            <span class="trait-name">自我效能感</span>
            <el-progress :percentage="Math.round(profile.self_efficacy * 100)" :stroke-width="8" :color="traitColor(profile.self_efficacy)" class="trait-bar" />
          </div>
          <div v-if="activeResult.ai_code_ratio !== undefined" class="trait-row">
            <span class="trait-name">AI 代码占比</span>
            <el-progress :percentage="Math.round(activeResult.ai_code_ratio * 100)" :stroke-width="8" color="#909399" class="trait-bar" />
          </div>
        </div>
      </div>

      <el-divider content-position="left">缺陷预判优先级</el-divider>
      <el-table :data="activeResult.predicted_vuln_priorities || []" size="small" empty-text="无预判结果">
        <el-table-column prop="type" label="漏洞类型" width="180">
          <template #default="{ row }">
            <el-tag size="small" effect="dark" type="danger">{{ row.type }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="概率" width="90">
          <template #default="{ row }">
            {{ Math.round((row.probability || 0) * 100) }}%
          </template>
        </el-table-column>
        <el-table-column prop="reason" label="理论依据" min-width="260" />
      </el-table>

      <el-divider content-position="left">测试建议</el-divider>
      <ul class="rec-list">
        <li v-for="(r, i) in activeResult.test_recommendations || []" :key="i">{{ r }}</li>
      </ul>
    </template>
    <el-empty v-else description="粘贴代码片段后点击「推测开发者画像」；若扫描任务已自动推测画像，结果将自动展示" :image-size="60" />
  </div>
</template>

<script setup>
// 心理学画像面板：对接后端 AI 代理 /ai/analyze-developer-psychology 与 /ai/detect-ai-code
// autoResult：扫描任务自动画像（vuln_evidence 中 AI_PSYCHOLOGY_PROFILE 证据），优先展示
import { ref, computed } from 'vue'
import { ElMessage } from 'element-plus'
import request from '@/utils/request'

const props = defineProps({
  vulnId: { type: Number, default: null },
  autoResult: { type: Object, default: null },
  readonly: { type: Boolean, default: false },
})

const SNIPPET_SEP = '\n-----\n'

const snippetsText = ref('')
const metadataText = ref('')
const loading = ref(false)
const result = ref(null)

const aiCheckText = ref('')
const aiCheckLoading = ref(false)
const aiCheckResult = ref(null)

// 自动画像优先：人工未重新分析时展示扫描任务自动画像
const activeResult = computed(() => result.value || props.autoResult)
const resultSource = computed(() =>
  result.value ? 'manual' : (props.autoResult ? 'auto' : null))

const profile = computed(() => (activeResult.value && activeResult.value.developer_profile) || {})

const BIG_FIVE = {
  conscientiousness: '尽责性', openness: '开放性', neuroticism: '神经质',
  agreeableness: '宜人性', extraversion: '外向性',
}
const COGNITIVE = { field_dependence: '场依存性', impulsivity: '冲动性' }
const MOTIVATION = { need_for_achievement: '成就需求', fear_of_failure: '失败恐惧' }

function bigFiveLabel(k) { return BIG_FIVE[k] || k }
function cognitiveLabel(k) { return COGNITIVE[k] || k }
function motivationLabel(k) { return MOTIVATION[k] || k }
function traitColor(v) {
  if (v >= 0.7) return '#f56c6c'
  if (v >= 0.4) return '#e6a23c'
  return '#67c23a'
}

async function handleAnalyze() {
  const snippets = snippetsText.value.split(SNIPPET_SEP).map((s) => s.trim()).filter(Boolean)
  if (!snippets.length) {
    ElMessage.warning('请至少粘贴一个代码片段')
    return
  }
  let repoMetadata = {}
  try {
    if (metadataText.value.trim()) repoMetadata = JSON.parse(metadataText.value)
  } catch (e) {
    ElMessage.warning('仓库元数据不是合法 JSON，已忽略')
  }
  loading.value = true
  try {
    const res = await request.post('/ai/analyze-developer-psychology', {
      vulnId: props.vulnId || undefined,
      code_snippets: snippets,
      repo_metadata: repoMetadata,
    }, { timeout: 120000 })
    if (res.code === 200) {
      result.value = res.data
    }
  } finally {
    loading.value = false
  }
}

async function handleDetectAiCode() {
  if (aiCheckText.value.trim().length < 10) {
    ElMessage.warning('代码片段过短（至少 10 个字符）')
    return
  }
  aiCheckLoading.value = true
  try {
    const res = await request.post('/ai/detect-ai-code', {
      vulnId: props.vulnId || undefined,
      code_snippet: aiCheckText.value,
    }, { timeout: 120000 })
    if (res.code === 200) {
      aiCheckResult.value = res.data
    }
  } finally {
    aiCheckLoading.value = false
  }
}
</script>

<style scoped>
.psych-panel { padding: 4px; }
.aicheck-row { display: flex; gap: 8px; align-items: flex-start; }
.aicheck-btn { flex-shrink: 0; }
.aicheck-result { margin-top: 8px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.aicheck-conf { font-size: 12px; }
.sig-tag { margin-right: 4px; }
.profile-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px; }
.profile-card { border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 6px; padding: 10px; }
.profile-title { font-weight: 600; margin-bottom: 8px; }
.trait-row { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.trait-name { width: 76px; font-size: 12px; flex-shrink: 0; }
.trait-bar { flex: 1; }
.rec-list { margin: 0; padding-left: 18px; line-height: 1.8; font-size: 13px; }
.auto-hint { margin-bottom: 10px; font-size: 12px; color: #94a3b8; line-height: 1.6; }
</style>
