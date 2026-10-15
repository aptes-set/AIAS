<template>
  <!-- 开发者思维面板（模块一）：从开发者视角匹配漏洞产生的思维模式 -->
  <div class="dev-mindset-panel">
    <el-form v-if="!readonly" label-width="90px" size="small">
      <el-form-item label="代码特征">
        <el-input v-model="codeFeaturesText" type="textarea" :rows="3"
                  placeholder="每行一条，如：Controller 层直接查询数据，无权限注解" />
      </el-form-item>
      <el-form-item label="API 模式">
        <el-input v-model="apiPatternsText" type="textarea" :rows="3"
                  placeholder="每行一条，如：GET /api/order/detail?id=123" />
      </el-form-item>
      <el-form-item label="框架线索">
        <el-input v-model="frameworkHintsText" type="textarea" :rows="2"
                  placeholder="每行一条，如：Spring Boot / Vue3 SPA" />
      </el-form-item>
      <el-form-item>
        <el-button size="small" plain @click="fillIdorPreset">IDOR 场景预填</el-button>
        <el-button size="small" plain @click="fillLogicPreset">逻辑绕过场景预填</el-button>
        <el-button type="primary" :loading="loading" @click="handleAnalyze">AI 匹配开发者思维</el-button>
      </el-form-item>
    </el-form>

    <template v-if="activeResult">
      <div class="result-header">
        <el-tag v-if="resultSource === 'auto'" type="success" effect="dark" size="small">扫描任务自动分析</el-tag>
        <el-tag v-if="activeResult.fallback" type="warning" size="small">规则引擎降级</el-tag>
        <el-tag type="info" size="small">{{ activeResult.model }}</el-tag>
      </div>

      <el-divider content-position="left">匹配的思维模式</el-divider>
      <el-table :data="activeResult.matched_patterns || []" size="small" empty-text="未匹配到思维模式">
        <el-table-column prop="pattern_name" label="模式" width="150" />
        <el-table-column prop="category" label="类别" width="100" />
        <el-table-column label="置信度" width="90">
          <template #default="{ row }">
            <el-tag size="small" effect="dark" type="danger">{{ Math.round((row.confidence || 0) * 100) }}%</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="关联 CWE" width="150">
          <template #default="{ row }">
            <el-tag v-for="c in row.cwe_refs" :key="c" size="small" type="warning" class="cwe-tag">{{ c }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="evidence" label="匹配证据" min-width="220" show-overflow-tooltip />
      </el-table>

      <el-descriptions :column="1" border size="small" class="mindset-desc">
        <el-descriptions-item label="预判漏洞类型">
          <el-tag v-for="t in activeResult.predicted_vuln_types || []" :key="t" size="small" effect="dark" type="danger" class="vuln-tag">{{ t }}</el-tag>
          <span v-if="!(activeResult.predicted_vuln_types || []).length">无</span>
        </el-descriptions-item>
        <el-descriptions-item label="风险模块">
          <el-tag v-for="m in activeResult.risk_modules || []" :key="m" size="small" type="warning" class="vuln-tag">{{ m }}</el-tag>
          <span v-if="!(activeResult.risk_modules || []).length">无</span>
        </el-descriptions-item>
        <el-descriptions-item label="推理说明">{{ activeResult.explanation }}</el-descriptions-item>
      </el-descriptions>
      <div v-if="resultSource === 'auto'" class="auto-hint">以上为扫描任务自动产生的开发者思维匹配结果（引擎收集代码特征/API 模式后调用 AI 中台），可在上方人工输入补充线索重新分析。</div>
    </template>
    <el-empty v-else description="填写线索后点击「AI 匹配开发者思维」，从开发者视角预判漏洞；若扫描任务已自动分析，结果将自动展示" :image-size="60" />
  </div>
</template>

<script setup>
// 开发者思维面板：对接后端 AI 代理 /ai/analyze-dev-mindset（模块一 1.2）
// autoResult：扫描任务自动分析结果（vuln_evidence 中 AI_DEV_MINDSET 证据），
// 优先展示；人工点击分析后以人工结果覆盖展示
import { ref, computed } from 'vue'
import { ElMessage } from 'element-plus'
import request from '@/utils/request'

const props = defineProps({
  vulnId: { type: Number, default: null },
  autoResult: { type: Object, default: null },
  readonly: { type: Boolean, default: false },
})

const codeFeaturesText = ref('')
const apiPatternsText = ref('')
const frameworkHintsText = ref('')
const loading = ref(false)
const result = ref(null)

// 自动结果优先：人工未重新分析时展示扫描任务自动结果
const activeResult = computed(() => result.value || props.autoResult)
const resultSource = computed(() =>
  result.value ? 'manual' : (props.autoResult ? 'auto' : null))

function toLines(text) {
  return text.split('\n').map((t) => t.trim()).filter(Boolean)
}

function fillIdorPreset() {
  codeFeaturesText.value = 'Controller 层直接查询数据，无 @PreAuthorize 注解\n前端隐藏按钮而非后端拦截\n资源 ID 作为 URL 参数直接传入'
  apiPatternsText.value = 'GET /api/order/detail?id=123\nGET /api/user/{id}/profile'
  frameworkHintsText.value = 'Spring Boot\nVue3 SPA'
}

function fillLogicPreset() {
  codeFeaturesText.value = '支付金额由前端传入，服务端未二次校验\n优惠券可重复使用，无幂等控制\n下单与库存扣减非原子操作'
  apiPatternsText.value = 'POST /api/order/create\nPOST /api/coupon/apply'
  frameworkHintsText.value = 'Spring Boot\n微服务'
}

async function handleAnalyze() {
  const codeFeatures = toLines(codeFeaturesText.value)
  const apiPatterns = toLines(apiPatternsText.value)
  const frameworkHints = toLines(frameworkHintsText.value)
  if (!codeFeatures.length && !apiPatterns.length && !frameworkHints.length) {
    ElMessage.warning('请至少填写一项线索')
    return
  }
  loading.value = true
  try {
    const res = await request.post('/ai/analyze-dev-mindset', {
      vulnId: props.vulnId || undefined,
      code_features: codeFeatures,
      api_patterns: apiPatterns,
      framework_hints: frameworkHints,
    }, { timeout: 120000 })
    if (res.code === 200) {
      result.value = res.data
    }
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.dev-mindset-panel { padding: 4px; }
.result-header { display: flex; gap: 8px; margin-top: 4px; }
.cwe-tag { margin-right: 4px; }
.vuln-tag { margin-right: 4px; }
.mindset-desc { margin-top: 10px; }
.auto-hint { margin-top: 10px; font-size: 12px; color: #94a3b8; line-height: 1.6; }
</style>
