<template>
  <!-- 人工研判面板（模块二）：结构化沉淀安全研究员的研判过程 -->
  <div class="expert-panel">
    <!-- 已有研判记录 -->
    <div class="records-header">
      <span class="section-title">研判记录</span>
      <el-button size="small" type="primary" plain @click="openCreate">新增研判</el-button>
      <el-button size="small" :loading="listLoading" @click="loadList">刷新</el-button>
    </div>
    <el-table :data="records" size="small" v-loading="listLoading" empty-text="暂无研判记录">
      <el-table-column prop="vulnType" label="漏洞类型" width="150">
        <template #default="{ row }">
          <el-tag size="small" effect="dark" :type="conclusionTagType(row.conclusion)">{{ vulnTypeLabel(row.vulnType) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="conclusion" label="结论" width="110">
        <template #default="{ row }">
          <el-tag size="small" :type="conclusionTagType(row.conclusion)">{{ conclusionLabel(row.conclusion) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="attackChain" label="攻击链路" min-width="220">
        <template #default="{ row }">{{ chainSummary(row.attackChain) }}</template>
      </el-table-column>
      <el-table-column prop="createTime" label="时间" width="170" />
      <el-table-column label="操作" width="150" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
          <el-button link type="danger" size="small" @click="handleDelete(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>
    <el-pagination
      v-if="total > pageSize"
      layout="prev, pager, next" :total="total" :page-size="pageSize"
      :current-page="pageNum" @current-change="(p) => { pageNum = p; loadList() }"
      style="margin-top: 8px; justify-content: flex-end;" />

    <!-- AI 自动研判结果（模块六：扫描任务自动分析，人工可一键引用并修正） -->
    <template v-if="aiSummaryLines.length">
      <el-divider content-position="left">AI 自动研判结果</el-divider>
      <div class="ai-evidence-card">
        <div v-for="(line, idx) in aiSummaryLines" :key="idx" class="ai-evidence-line">{{ line }}</div>
        <div class="ai-evidence-actions">
          <el-button size="small" type="primary" plain @click="applyAiEvidence">引用 AI 结果到表单</el-button>
          <span class="ai-evidence-hint">引用后可修改 AI 结论、补充攻击链、修正置信度；提交时将记录人工与 AI 的差异</span>
        </div>
      </div>
    </template>

    <!-- 研判表单 -->
    <el-divider content-position="left">{{ editingId ? '编辑研判' : '新增研判' }}</el-divider>
    <el-form :model="form" label-width="90px" size="small">
      <el-form-item label="漏洞类型" required>
        <el-select v-model="form.vulnType" placeholder="选择漏洞类型" style="width: 240px;">
          <el-option v-for="t in vulnTypes" :key="t.value" :label="t.label" :value="t.value" />
        </el-select>
      </el-form-item>
      <el-form-item label="攻击链路" required>
        <div class="chain-steps">
          <div v-for="(step, idx) in form.attackChain" :key="idx" class="chain-step-row">
            <el-tag size="small" type="info" class="step-no">{{ idx + 1 }}</el-tag>
            <el-input v-model="step.action" placeholder="动作（如：替换 id=123 为 id=124）" class="step-input" />
            <el-input v-model="step.result" placeholder="结果（如：返回 B 的订单）" class="step-input" />
            <el-button link type="danger" @click="form.attackChain.splice(idx, 1)">移除</el-button>
          </div>
          <el-button size="small" plain type="primary" @click="form.attackChain.push({ action: '', result: '' })">
            + 添加步骤
          </el-button>
        </div>
      </el-form-item>
      <el-form-item label="关键参数">
        <div class="chain-steps">
          <div v-for="(p, idx) in form.keyParams" :key="idx" class="chain-step-row">
            <el-input v-model="p.name" placeholder="参数名" class="step-input-sm" />
            <el-select v-model="p.type" class="step-input-sm" placeholder="类型">
              <el-option label="资源 ID" value="resource_id" />
              <el-option label="会话凭证" value="session_credential" />
              <el-option label="业务引用" value="business_ref" />
              <el-option label="状态字段" value="state_field" />
            </el-select>
            <el-select v-model="p.risk" class="step-input-sm" placeholder="风险">
              <el-option label="IDOR" value="idor" />
              <el-option label="越权" value="privilege_escalation" />
              <el-option label="无" value="none" />
            </el-select>
            <el-button link type="danger" @click="form.keyParams.splice(idx, 1)">移除</el-button>
          </div>
          <el-button size="small" plain @click="form.keyParams.push({ name: '', type: 'resource_id', risk: 'idor' })">
            + 标记关键参数
          </el-button>
        </div>
      </el-form-item>
      <el-form-item label="关键证据">
        <el-input v-model="form.keyEvidenceText" type="textarea" :rows="2"
                  placeholder="证据描述（如：替换 ID 后响应包含其他用户手机号；多行多条，每行一条）" />
      </el-form-item>
      <el-form-item label="结论" required>
        <el-radio-group v-model="form.conclusion">
          <el-radio-button value="confirmed">确认</el-radio-button>
          <el-radio-button value="suspected">疑似</el-radio-button>
          <el-radio-button value="false_positive">误报</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="补充说明">
        <el-input v-model="form.expertNotes" type="textarea" :rows="2" placeholder="人工补充说明（可选）" />
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="saving" @click="handleSave">
          {{ editingId ? '保存修改' : '保存研判' }}
        </el-button>
        <el-button v-if="editingId" @click="resetForm">取消编辑</el-button>
        <span v-if="savingHint" class="save-hint">{{ savingHint }}</span>
      </el-form-item>
    </el-form>
  </div>
</template>

<script setup>
// 人工研判面板：CRUD 走后端 /api/expert-analysis（归属校验 + 限流由后端保证）；
// 保存成功后后端异步调用 AI 中台 convert-expert-signal 生成训练信号（前端无需等待）。
// aiEvidence：漏洞详情传入的 AI 自动分析结果（vuln_evidence 中 AI_* 证据），
// 可一键引用到表单；后端按 AI 风险等级与人工结论比对生成 aiDiff 差异标记。
import { ref, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '@/utils/request'

const props = defineProps({
  vulnId: { type: Number, default: null },
  // { devMindset, psychology, dataflow, blackbox, fusion }（解析自 AI_* 证据，均可为空）
  aiEvidence: { type: Object, default: null },
})

const VULN_TYPES = [
  { value: 'idor', label: '水平越权 (IDOR)' },
  { value: 'privilege_escalation', label: '垂直越权' },
  { value: 'logic_bypass', label: '逻辑绕过' },
  { value: 'unauthorized_access', label: '未授权访问' },
  { value: 'info_leak', label: '信息泄露' },
  { value: 'race_condition', label: '条件竞争' },
  { value: 'other', label: '其他' },
]

const records = ref([])
const total = ref(0)
const pageNum = ref(1)
const pageSize = ref(5)
const listLoading = ref(false)
const saving = ref(false)
const savingHint = ref('')
const editingId = ref(null)

const form = ref(emptyForm())

// ===== AI 自动研判结果摘要与引用（模块六协同闭环）=====
const aiConclusion = ref('')
const aiReferenceJson = ref('')

const aiSummaryLines = computed(() => {
  const ev = props.aiEvidence || {}
  const lines = []
  if (ev.fusion) {
    lines.push(`【证据融合】综合置信度 ${Math.round((ev.fusion.fused_score || 0) * 100)}%（${riskLabelOf(ev.fusion.risk_level)}），融合 ${ev.fusion.evidence_count ?? '-'} 条证据`)
  }
  if (ev.devMindset) {
    lines.push(`【开发者思维】预判漏洞类型：${(ev.devMindset.predicted_vuln_types || []).join('、') || '无'}；${ev.devMindset.explanation || ''}`)
  }
  if (ev.psychology) {
    const priorities = (ev.psychology.predicted_vuln_priorities || [])
      .map((p) => `${p.type}(${Math.round((p.probability || 0) * 100)}%)`).join('、')
    lines.push(`【心理学画像】缺陷预判：${priorities || '无'}`)
  }
  if (ev.dataflow && (ev.dataflow.findings || []).length) {
    lines.push(`【数据流推理】${ev.dataflow.findings.length} 条风险：${ev.dataflow.findings.map((f) => `${f.endpoint || ''}(${f.risk_type || ''})`).join('、')}`)
  }
  if (ev.blackbox) {
    lines.push(`【AI 黑盒测试】自动执行 ${ev.blackbox.suggestions_total ?? 0} 条建议，确认 ${ev.blackbox.confirmed_findings ?? 0} 条发现`)
  }
  return lines
})

function riskLabelOf(level) {
  return { high: '高风险', medium: '中风险', low: '低风险', info: '信息', none: '无风险' }[level] || level || '未知'
}

function applyAiEvidence() {
  const ev = props.aiEvidence || {}
  // 攻击链预填：优先用 AI 黑盒测试确认的发现，其次数据流推理建议
  const chain = []
  for (const f of (ev.blackbox && ev.blackbox.findings) || []) {
    chain.push({
      action: `访问 ${f.url || '目标接口'}（替换参数 ${f.param || '-'}）`,
      result: `AI 黑盒测试确认 ${f.risk_type || '越权'} 风险，置信度 ${Math.round((f.confidence || 0) * 100)}%`,
    })
  }
  if (!chain.length && (ev.dataflow && ev.dataflow.findings || []).length) {
    for (const f of ev.dataflow.findings.slice(0, 3)) {
      chain.push({
        action: `按 AI 建议测试 ${f.endpoint || '目标接口'}（参数 ${f.param || '-'}）`,
        result: f.test_suggestion || '待人工验证',
      })
    }
  }
  if (!chain.length) {
    chain.push({ action: '复现 AI 推理的攻击路径', result: (ev.fusion && ev.fusion.reasoning) || '' })
  }
  form.value.attackChain = chain.slice(0, 5)
  // 关键证据：AI 推理说明作为证据条目（type 标注 ai_reference 供训练信号识别）
  const evidences = []
  if (ev.fusion && ev.fusion.reasoning) evidences.push(`[AI 证据融合] ${ev.fusion.reasoning}`)
  for (const f of ((ev.dataflow && ev.dataflow.findings) || []).slice(0, 3)) {
    evidences.push(`[AI 数据流推理] ${f.endpoint || ''}: ${f.reasoning || ''}`)
  }
  if (ev.devMindset && ev.devMindset.explanation) evidences.push(`[AI 开发者思维] ${ev.devMindset.explanation}`)
  form.value.keyEvidenceText = evidences.join('\n')
  // AI 结论概要带入补充说明，人工可修改/修正置信度表述
  form.value.expertNotes = aiSummaryLines.value.join('\n')
  aiConclusion.value = (ev.fusion && ev.fusion.risk_level) || ''
  aiReferenceJson.value = JSON.stringify(ev).slice(0, 7000)
  ElMessage.success('已引用 AI 分析结果，请人工修正结论、攻击链与置信度后提交')
}

function emptyForm() {
  return {
    vulnType: 'idor',
    attackChain: [{ action: '', result: '' }],
    keyParams: [],
    keyEvidenceText: '',
    conclusion: 'confirmed',
    expertNotes: '',
  }
}

const vulnTypes = VULN_TYPES
function vulnTypeLabel(v) {
  const hit = VULN_TYPES.find((t) => t.value === v)
  return hit ? hit.label : v
}
function conclusionLabel(c) {
  return { confirmed: '已确认', suspected: '疑似', false_positive: '误报' }[c] || c
}
function conclusionTagType(c) {
  return { confirmed: 'danger', suspected: 'warning', false_positive: 'info' }[c] || 'info'
}
function chainSummary(json) {
  try {
    const steps = typeof json === 'string' ? JSON.parse(json) : json
    return (steps || []).map((s, i) => `${i + 1}. ${s.action}`).join('  →  ')
  } catch (e) {
    return '-'
  }
}

async function loadList() {
  listLoading.value = true
  try {
    const params = { pageNum: pageNum.value, pageSize: pageSize.value }
    if (props.vulnId) params.vulnId = props.vulnId
    const res = await request.get('/expert-analysis', { params })
    if (res.code === 200) {
      records.value = res.data.records || []
      total.value = Number(res.data.total || 0)
    }
  } finally {
    listLoading.value = false
  }
}

function openCreate() {
  editingId.value = null
  form.value = emptyForm()
}

function openEdit(row) {
  editingId.value = row.id
  let chain = [{ action: '', result: '' }]
  let params = []
  try { chain = JSON.parse(row.attackChain || '[]') } catch (e) { /* 保持默认 */ }
  try { params = JSON.parse(row.keyParams || '[]') } catch (e) { /* 保持默认 */ }
  let evidence = ''
  try {
    evidence = (JSON.parse(row.keyEvidence || '[]'))
      .map((e) => e.description || e.type || '').filter(Boolean).join('\n')
  } catch (e) { /* 保持默认 */ }
  form.value = {
    vulnType: row.vulnType || 'idor',
    attackChain: chain.length ? chain : [{ action: '', result: '' }],
    keyParams: params || [],
    keyEvidenceText: evidence,
    conclusion: row.conclusion || 'confirmed',
    expertNotes: row.expertNotes || '',
  }
}

function resetForm() {
  editingId.value = null
  form.value = emptyForm()
}

async function handleSave() {
  if (!form.value.attackChain.some((s) => s.action && s.action.trim())) {
    ElMessage.warning('请至少填写一个攻击链步骤动作')
    return
  }
  saving.value = true
  savingHint.value = ''
  try {
    const payload = {
      vulnId: props.vulnId || undefined,
      vulnType: form.value.vulnType,
      attackChain: form.value.attackChain.filter((s) => s.action && s.action.trim()),
      keyParams: form.value.keyParams.filter((p) => p.name && p.name.trim()),
      keyEvidence: form.value.keyEvidenceText
        .split('\n').map((t) => t.trim()).filter(Boolean)
        .map((t) => ({ type: 'manual_observation', description: t })),
      conclusion: form.value.conclusion,
      expertNotes: form.value.expertNotes,
      // 引用的 AI 结论与快照：后端据此生成 aiDiff 差异标记并注入训练信号
      aiConclusion: aiConclusion.value || undefined,
      aiReference: aiReferenceJson.value || undefined,
    }
    const res = editingId.value
      ? await request.put(`/expert-analysis/${editingId.value}`, payload)
      : await request.post('/expert-analysis', payload)
    if (res.code === 200) {
      ElMessage.success(editingId.value ? '研判已更新' : '研判已保存')
      savingHint.value = '已提交，AI 训练信号正在后台生成'
      resetForm()
      await loadList()
    }
  } finally {
    saving.value = false
  }
}

async function handleDelete(row) {
  await ElMessageBox.confirm('确定删除该研判记录？', '确认', { type: 'warning' })
  const res = await request.delete(`/expert-analysis/${row.id}`)
  if (res.code === 200) {
    ElMessage.success('已删除')
    await loadList()
  }
}

onMounted(loadList)
</script>

<style scoped>
.expert-panel { padding: 4px; }
.section-title { font-weight: 600; margin-right: 12px; }
.records-header { display: flex; align-items: center; margin-bottom: 8px; }
.ai-evidence-card {
  border: 1px solid rgba(79, 140, 247, 0.35);
  background: rgba(79, 140, 247, 0.08);
  border-radius: 6px;
  padding: 10px 12px;
}
.ai-evidence-line { font-size: 12px; line-height: 1.8; color: #e2e8f0; }
.ai-evidence-actions { margin-top: 8px; display: flex; align-items: center; gap: 10px; }
.ai-evidence-hint { font-size: 12px; color: #94a3b8; }
.chain-steps { width: 100%; }
.chain-step-row { display: flex; align-items: center; gap: 6px; margin-bottom: 6px; }
.step-no { flex-shrink: 0; }
.step-input { flex: 1; }
.step-input-sm { width: 150px; }
.save-hint { margin-left: 10px; color: var(--el-color-primary); font-size: 12px; }
</style>
