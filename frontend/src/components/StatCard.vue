<template>
  <button
    type="button"
    class="sx-stat"
    :class="[`sx-stat--${accent}`, { 'is-loading': loading }]"
    :aria-label="ariaLabel || `${label}：${displayValue}${unit}`"
    @click="$emit('open')"
  >
    <span class="sx-stat__head">
      <span class="sx-stat__label">{{ label }}</span>
      <span v-if="icon" class="sx-stat__icon" aria-hidden="true">
        <el-icon :size="16"><component :is="icon" /></el-icon>
      </span>
    </span>

    <span class="sx-stat__body">
      <template v-if="loading">
        <span class="sx-skel sx-skel--value" aria-hidden="true"></span>
      </template>
      <template v-else>
        <span class="sx-stat__value">{{ displayValue }}</span>
        <span v-if="unit && displayValue !== '--'" class="sx-stat__unit">{{ unit }}</span>
      </template>
    </span>

    <span class="sx-stat__foot">
      <span
        v-if="loading"
        class="sx-skel sx-skel--delta"
        aria-hidden="true"
      ></span>
      <span v-else class="sx-stat__delta" :class="`is-${deltaState}`">
        <el-icon v-if="deltaState !== 'flat'" :size="12" aria-hidden="true">
          <ArrowUpBold v-if="delta > 0" />
          <ArrowDownBold v-else />
        </el-icon>
        <span>{{ deltaText }}</span>
      </span>

      <svg
        v-if="spark && !loading"
        class="sx-stat__spark"
        :viewBox="`0 0 ${spark.width} ${spark.height}`"
        preserveAspectRatio="none"
        aria-hidden="true"
        focusable="false"
      >
        <path class="sx-stat__spark-area" :d="spark.area" />
        <path class="sx-stat__spark-line" :d="spark.line" />
        <circle class="sx-stat__spark-dot" :cx="spark.lastX" :cy="spark.lastY" r="1.8" />
      </svg>
    </span>

    <span v-if="hint && !loading" class="sx-stat__hint">{{ hint }}</span>
  </button>
</template>

<script setup>
import { computed } from 'vue'
import { ArrowUpBold, ArrowDownBold } from '@element-plus/icons-vue'

const props = defineProps({
  label: { type: String, required: true },
  value: { type: [Number, String], default: null },
  unit: { type: String, default: '' },
  hint: { type: String, default: '' },
  icon: { type: [Object, Function], default: null },
  series: { type: Array, default: () => [] },
  delta: { type: Number, default: null },
  deltaLabel: { type: String, default: '较昨日' },
  // risk：上升为风险（红）；info：中性（灰/主色）
  polarity: { type: String, default: 'info' },
  // default | danger | primary | success
  accent: { type: String, default: 'default' },
  loading: { type: Boolean, default: false },
  ariaLabel: { type: String, default: '' }
})

defineEmits(['open'])

const countFormatter = new Intl.NumberFormat('zh-CN')

const displayValue = computed(() => {
  if (props.value === null || props.value === undefined || props.value === '') return '--'
  const num = Number(props.value)
  return Number.isFinite(num) ? countFormatter.format(num) : String(props.value)
})

const deltaState = computed(() => {
  if (props.delta === null || props.delta === undefined || props.delta === 0) return 'flat'
  if (props.polarity === 'risk') return props.delta > 0 ? 'bad' : 'good'
  return 'info'
})

const deltaText = computed(() => {
  if (props.delta === null || props.delta === undefined) return `— ${props.deltaLabel}`
  if (props.delta === 0) return `持平 ${props.deltaLabel}`
  const sign = props.delta > 0 ? '+' : '-'
  return `${sign}${countFormatter.format(Math.abs(props.delta))} ${props.deltaLabel}`
})

// 纯 SVG 迷你趋势线：避免为每张 KPI 卡再实例化一个 ECharts 实例
const spark = computed(() => {
  const values = Array.isArray(props.series)
    ? props.series.map((item) => Number(item) || 0)
    : []
  if (values.length < 2) return null

  const width = 88
  const height = 26
  const pad = 2
  const min = Math.min(...values)
  const max = Math.max(...values)
  const span = max - min
  const step = (width - pad * 2) / (values.length - 1)

  const points = values.map((item, index) => {
    const x = pad + index * step
    const y = span === 0
      ? height / 2
      : pad + (1 - (item - min) / span) * (height - pad * 2)
    return { x, y }
  })

  const line = points
    .map((point, index) => `${index === 0 ? 'M' : 'L'}${point.x.toFixed(1)},${point.y.toFixed(1)}`)
    .join(' ')
  const area = `${line} L${points[points.length - 1].x.toFixed(1)},${height} L${points[0].x.toFixed(1)},${height} Z`

  return {
    width,
    height,
    line,
    area,
    lastX: points[points.length - 1].x.toFixed(1),
    lastY: points[points.length - 1].y.toFixed(1)
  }
})
</script>

<style scoped>
.sx-stat {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
  min-height: 124px;
  padding: 14px 16px;
  text-align: left;
  color: var(--sx-ink);
  font: inherit;
  background: var(--sx-surface);
  border: 1px solid var(--sx-line);
  border-radius: var(--sx-radius);
  box-shadow: var(--sx-shadow);
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.sx-stat:hover {
  background: var(--sx-surface-2);
  border-color: var(--sx-line-strong);
}

.sx-stat:focus-visible {
  outline: 2px solid var(--sx-primary);
  outline-offset: 2px;
}

.sx-stat__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.sx-stat__label {
  font-size: 13px;
  font-weight: 500;
  color: var(--sx-ink-2);
  letter-spacing: 0.01em;
}

.sx-stat__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border-radius: 8px;
  color: var(--sx-ink-2);
  background: rgba(148, 163, 184, 0.08);
}

.sx-stat--danger .sx-stat__icon {
  color: var(--sx-danger);
  background: var(--sx-danger-soft);
}

.sx-stat--primary .sx-stat__icon {
  color: var(--sx-primary);
  background: var(--sx-primary-soft);
}

.sx-stat--success .sx-stat__icon {
  color: var(--sx-success);
  background: var(--sx-success-soft);
}

.sx-stat__body {
  display: flex;
  align-items: baseline;
  gap: 4px;
  min-height: 32px;
}

.sx-stat__value {
  font-size: 26px;
  font-weight: 600;
  line-height: 1.15;
  letter-spacing: -0.01em;
  font-variant-numeric: tabular-nums;
}

.sx-stat__unit {
  font-size: 12px;
  color: var(--sx-ink-3);
}

.sx-stat__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  min-height: 26px;
}

.sx-stat__delta {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  line-height: 1;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.sx-stat__delta.is-bad { color: var(--sx-danger); }
.sx-stat__delta.is-good { color: var(--sx-success); }
.sx-stat__delta.is-info { color: var(--sx-primary); }
.sx-stat__delta.is-flat { color: var(--sx-ink-3); }

.sx-stat__spark {
  flex: none;
  width: 88px;
  height: 26px;
  color: var(--sx-primary);
  overflow: visible;
}

.sx-stat--danger .sx-stat__spark { color: var(--sx-danger); }
.sx-stat--success .sx-stat__spark { color: var(--sx-success); }

.sx-stat__spark-line {
  fill: none;
  stroke: currentColor;
  stroke-width: 1.5;
  stroke-linecap: round;
  stroke-linejoin: round;
  vector-effect: non-scaling-stroke;
}

.sx-stat__spark-area {
  fill: currentColor;
  fill-opacity: 0.1;
  stroke: none;
}

.sx-stat__spark-dot {
  fill: currentColor;
  stroke: var(--sx-surface);
  stroke-width: 1;
}

.sx-stat__hint {
  font-size: 12px;
  color: var(--sx-ink-3);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.sx-skel--value {
  width: 84px;
  height: 28px;
}

.sx-skel--delta {
  width: 96px;
  height: 12px;
}

@media (max-width: 767px) {
  .sx-stat {
    min-height: 112px;
  }

  .sx-stat__value {
    font-size: 23px;
  }
}
</style>
