<template>
  <div class="sx-donut">
    <div class="sx-donut__chart">
      <div
        ref="chartEl"
        class="sx-chart-canvas sx-chart-canvas--donut"
        role="img"
        :aria-label="ariaLabel"
      ></div>

      <div v-if="state === 'loading'" class="sx-state" role="status" aria-label="风险分布加载中">
        <span class="sx-skel sx-skel--donut" aria-hidden="true"></span>
        <span class="sx-skel sx-skel--line" aria-hidden="true"></span>
        <span class="sx-skel sx-skel--line is-short" aria-hidden="true"></span>
      </div>

      <div v-else-if="state === 'error'" class="sx-state" role="alert">
        <span class="sx-state__icon" aria-hidden="true">
          <el-icon :size="16"><Warning /></el-icon>
        </span>
        <p class="sx-state__title">风险分布加载失败</p>
        <p class="sx-state__sub">接口暂时不可用</p>
        <el-button size="small" @click="$emit('retry')">重试</el-button>
      </div>

      <div v-else-if="state === 'empty'" class="sx-state">
        <span class="sx-state__icon" aria-hidden="true">
          <el-icon :size="16"><PieChart /></el-icon>
        </span>
        <p class="sx-state__title">暂无漏洞数据</p>
        <p class="sx-state__sub">运行一次扫描后，这里会展示风险等级分布</p>
        <el-button size="small" type="primary" @click="$emit('action')">去创建任务</el-button>
      </div>
    </div>

    <ul v-if="state === 'ready'" class="sx-donut__legend" aria-label="漏洞等级明细">
      <li v-for="item in items" :key="item.name" class="sx-donut__row">
        <span class="sx-donut__dot" :style="{ background: item.color }" aria-hidden="true"></span>
        <span class="sx-donut__name">{{ item.name }}</span>
        <span class="sx-donut__count">{{ formatCount(item.value) }}</span>
        <span class="sx-donut__pct">{{ item.percent }}%</span>
      </li>
    </ul>
  </div>
</template>

<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import { PieChart, Warning } from '@element-plus/icons-vue'

const props = defineProps({
  items: { type: Array, default: () => [] },
  total: { type: Number, default: 0 },
  state: { type: String, default: 'loading' },
  ariaLabel: { type: String, default: '漏洞风险等级分布环形图' }
})

defineEmits(['retry', 'action'])

const chartEl = ref(null)
const countFormatter = new Intl.NumberFormat('zh-CN')
let chart = null
let observer = null

function formatCount(value) {
  const num = Number(value) || 0
  return countFormatter.format(num)
}

function buildOption() {
  const data = props.items
    .filter((item) => Number(item.value) > 0)
    .map((item) => ({
      name: item.name,
      value: Number(item.value),
      itemStyle: { color: item.color }
    }))

  return {
    animationDuration: 350,
    tooltip: {
      trigger: 'item',
      backgroundColor: '#131c2c',
      borderColor: 'rgba(148, 163, 184, 0.22)',
      borderWidth: 1,
      padding: [8, 10],
      textStyle: { color: '#e7edf7', fontSize: 12 },
      formatter: '{b}：{c} 个（{d}%）'
    },
    title: {
      text: formatCount(props.total),
      subtext: '漏洞总数',
      left: 'center',
      top: '39%',
      itemGap: 2,
      textStyle: {
        color: '#e7edf7',
        fontSize: 24,
        fontWeight: 600,
        fontFamily: 'inherit'
      },
      subtextStyle: {
        color: '#7a8aa1',
        fontSize: 11,
        fontFamily: 'inherit'
      }
    },
    series: [
      {
        type: 'pie',
        radius: ['62%', '84%'],
        center: ['50%', '50%'],
        minAngle: 2,
        avoidLabelOverlap: true,
        itemStyle: {
          borderColor: '#0f1623',
          borderWidth: 2,
          borderRadius: 2
        },
        label: { show: false },
        labelLine: { show: false },
        emphasis: {
          scale: true,
          scaleSize: 3,
          itemStyle: { shadowBlur: 10, shadowColor: 'rgba(0, 0, 0, 0.45)' }
        },
        data
      }
    ]
  }
}

function render() {
  if (props.state !== 'ready') {
    if (chart && !chart.isDisposed()) chart.clear()
    return
  }
  if (!chartEl.value) return
  if (!chart || chart.isDisposed()) {
    chart = echarts.init(chartEl.value)
  }
  chart.setOption(buildOption(), true)
  chart.resize()
}

onMounted(() => {
  render()
  if (typeof ResizeObserver !== 'undefined' && chartEl.value) {
    observer = new ResizeObserver(() => {
      if (chart && !chart.isDisposed()) chart.resize()
    })
    observer.observe(chartEl.value)
  }
})

watch(
  () => [props.items, props.total, props.state],
  () => nextTick(render),
  { deep: true }
)

onBeforeUnmount(() => {
  if (observer) {
    observer.disconnect()
    observer = null
  }
  if (chart && !chart.isDisposed()) {
    chart.dispose()
    chart = null
  }
})
</script>
