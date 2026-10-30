<template>
  <div class="expert-strategy" v-loading="loading">
    <el-card shadow="never" class="es-header">
      <div class="es-header__row">
        <div>
          <h3>专家策略</h3>
          <p>规则层 / 信号层 / 分支权重的只读视图：解释“为什么这条信号被分到这个 family”</p>
        </div>
        <div class="es-header__actions">
          <el-tag effect="plain">v{{ strategy?.version || '6.0' }}</el-tag>
          <button type="button" class="es-cta" @click="$router.push('/ai-pentest')">去 AI 一键测试 →</button>
        </div>
      </div>
    </el-card>

    <el-alert v-if="error" type="error" :closable="false" show-icon class="es-alert"
              :title="'策略数据加载失败：' + error" />

    <el-card shadow="never" class="es-panel">
      <template #header>
        <div class="es-panel__head">
          <span>匹配优先级</span>
          <span class="es-panel__sub">authz → web → business（业务关键词最宽，放最后避免抢占）</span>
        </div>
      </template>
      <div class="es-ranking">
        <div v-for="(g, i) in strategy?.ranking || []" :key="g" class="es-rank">
          <span class="es-rank__idx">{{ i + 1 }}</span>
          <span class="es-rank__name">{{ groupLabel(g) }}</span>
          <el-icon><Right /></el-icon>
        </div>
      </div>
    </el-card>

    <el-row :gutter="16" class="es-row">
      <el-col v-for="f in strategy?.families || []" :key="f.name" :xs="24" :sm="12" :lg="8">
        <el-card shadow="hover" class="es-card">
          <div class="es-card__head">
            <div>
              <span class="es-card__label">{{ f.label }}</span>
              <el-tag size="small" effect="plain" class="es-card__group">{{ groupLabel(f.group) }}</el-tag>
            </div>
            <span class="es-card__weight">{{ f.weight.toFixed(2) }}</span>
          </div>
          <el-progress :percentage="Math.round(f.weight * 100)" :stroke-width="7" :show-text="false" />
          <p class="es-card__desc">{{ f.description }}</p>
          <div class="es-card__kw">
            <el-tag v-for="k in f.keywords" :key="k" size="small" type="info" effect="plain">{{ k }}</el-tag>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-row :gutter="16" class="es-row">
      <el-col v-for="layer in strategy?.layers || []" :key="layer.key" :xs="24" :lg="8">
        <el-card shadow="never" class="es-layer">
          <template #header>
            <div class="es-panel__head">
              <span>{{ layer.name }}</span>
              <span class="es-panel__sub">权重 {{ layer.weight }}</span>
            </div>
          </template>
          <ul class="es-layer__list">
            <li v-for="item in layer.items" :key="item">{{ item }}</li>
          </ul>
        </el-card>
      </el-col>
    </el-row>

    <el-card shadow="never" class="es-note">
      <el-icon><InfoFilled /></el-icon>
      <span>{{ strategy?.note || '只读可视化；实际规划由确定性规则执行，LLM 仅兜底。' }}</span>
    </el-card>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { InfoFilled, Right } from '@element-plus/icons-vue'
import request from '@/utils/request'

const strategy = ref(null)
const loading = ref(false)
const error = ref('')

const GROUP_LABELS = {
  authz: '认证授权',
  web: 'Web 漏洞',
  business: '业务逻辑'
}

function groupLabel(g) {
  return GROUP_LABELS[g] || g
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await request.get('/ai/orchestrator/strategy')
    strategy.value = res?.data || res
  } catch (e) {
    error.value = e?.message || '网络错误'
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.expert-strategy { padding: 4px 2px 24px; }
.es-header__row { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; flex-wrap: wrap; }
.es-header h3 { margin: 0 0 4px; font-size: 18px; }
.es-header p { margin: 0; color: #94a3b8; font-size: 13px; }
.es-header__actions { display: flex; align-items: center; gap: 10px; }
.es-alert { margin: 12px 0; }
.es-panel { margin-top: 16px; border-radius: 12px; }
.es-panel__head { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.es-panel__sub { color: #94a3b8; font-size: 12px; }
.es-ranking { display: flex; gap: 12px; flex-wrap: wrap; align-items: center; }
.es-rank { display: flex; align-items: center; gap: 8px; padding: 8px 14px; border: 1px solid rgba(255,255,255,.1); border-radius: 999px; }
.es-rank__idx { width: 20px; height: 20px; border-radius: 50%; background: #4f8cf7; color: #fff; font-size: 12px; display: grid; place-items: center; }
.es-rank__name { font-size: 13px; }
.es-row { margin-top: 16px; }
.es-card { border-radius: 12px; height: 100%; }
.es-card__head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; margin-bottom: 10px; }
.es-card__label { font-size: 15px; font-weight: 600; }
.es-card__group { margin-left: 8px; }
.es-card__weight { font-size: 22px; font-weight: 700; color: #4f8cf7; font-variant-numeric: tabular-nums; }
.es-card__desc { color: #9ca3af; font-size: 12.5px; line-height: 1.6; margin: 10px 0; min-height: 40px; }
.es-card__kw { display: flex; flex-wrap: wrap; gap: 6px; }
.es-layer { border-radius: 12px; height: 100%; }
.es-layer__list { margin: 0; padding-left: 18px; color: #cbd5e1; font-size: 13px; line-height: 1.9; }
.es-note { margin-top: 16px; border-radius: 12px; display: flex; align-items: center; gap: 8px; color: #94a3b8; font-size: 12.5px; }
.es-cta { border: 1px solid rgba(79,140,247,.5); background: rgba(79,140,247,.12); color: #93b8ff; border-radius: 8px; padding: 8px 14px; font-size: 13px; cursor: pointer; transition: all .15s ease; }
.es-cta:hover { background: rgba(79,140,247,.22); color: #cfe0ff; }
</style>
