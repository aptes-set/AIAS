<template>
  <div class="sx-trend">
    <div
      ref="chartEl"
      class="sx-chart-canvas sx-chart-canvas--trend"
      role="img"
      :aria-label="ariaLabel"
    ></div>

    <div v-if="state === 'loading'" class="sx-state" role="status" aria-label="趋势图加载中">
      <span class="sx-skel sx-skel--chart" aria-hidden="true"></span>
    </div>

    <div v-else-if="state === 'error'" class="sx-state" role="alert">
      <span class="sx-state__icon" aria-hidden="true">
        <el-icon :size="16"><Warning /></el-icon>
      </span>
      <p class="sx-state__title">趋势数据加载失败</p>
      <p class="sx-state__sub">请检查网络后重试</p>
      <el-button size="small" @click="$emit('retry')">重试</el-button>
    </div>

    <div v-else-if="state === 'empty'" class="sx-state">
      <span class="sx-state__icon" aria-hidden="true">
        <el-icon :size="16"><DataLine /></el-icon>
      </span>
      <p class="sx-state__title">近 7 天暂无扫描与发现记录</p>
      <p class="sx-state__sub">创建扫描任务后，趋势会在此自动汇总</p>
      <el-button size="small" type="primary" @click="$emit('action')">新建扫描任务</el-button>
    </div>
  </div>
</template>

<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import { DataLine, Warning } from '@element-plus/icons-vue'

const props = defineProps({
  dates: { type: Array, default: () => [] },
  series: { type: Array, default: () => [] },
  state: { type: String, default: 'loading' },
  ariaLabel: { type: String, default: '近 7 天扫描与发现趋势折线图' }
})

defineEmits(['retry', 'action'])

const chartEl = ref(null)
let chart = null
let observer = null

function toRgba(hex, alpha) {
  const value = String(hex || '').replace('#', '')
  if (value.length !== 6) return `rgba(79, 140, 247, ${alpha})`
  const r = parseInt(value.slice(0, 2), 16)
  const g = parseInt(value.slice(2, 4), 16)
  const b = parseInt(value.slice(4, 6), 16)
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
}

function buildOption() {
  const series = props.series.map((item) => {
    const color = item.color || '#4f8cf7'
    return {
      name: item.name,
      type: 'line',
      data: item.data,
      smooth: 0.2,
      symbol: 'circle',
      symbolSize: 5,
      showSymbol: false,
      lineStyle: {
        width: item.dashed ? 1.5 : 2,
        color,
        type: item.dashed ? 'dashed' : 'solid'
      },
      itemStyle: { color },
      areaStyle: item.area
        ? {
            color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
              { offset: 0, color: toRgba(color, 0.16) },
              { offset: 1, color: toRgba(color, 0) }
            ])
          }
        : undefined,
      emphasis: { focus: 'series' }
    }
  })

  return {
    animationDuration: 350,
    color: props.series.map((item) => item.color),
    tooltip: {
      trigger: 'axis',
      backgroundColor: '#131c2c',
      borderColor: 'rgba(148, 163, 184, 0.22)',
      borderWidth: 1,
      padding: [8, 10],
      textStyle: { color: '#e7edf7', fontSize: 12 },
      axisPointer: {
        type: 'line',
        lineStyle: { color: 'rgba(148, 163, 184, 0.35)' }
      },
      formatter: (params) => {
        if (!Array.isArray(params) || params.length === 0) return ''
        const head = `<div style="color:#94a3b8;font-size:11px;margin-bottom:4px">${params[0].axisValue}</div>`
        const rows = params
          .map(
            (item) =>
              `<div style="display:flex;align-items:center;gap:6px;line-height:20px">${item.marker}<span style="flex:1">${item.seriesName}</span><strong style="font-variant-numeric:tabular-nums">${item.value}</strong></div>`
          )
          .join('')
        return head + rows
      }
    },
    grid: { left: 4, right: 12, top: 14, bottom: 2, containLabel: true },
    xAxis: {
      type: 'category',
      data: props.dates,
      boundaryGap: false,
      axisLine: { lineStyle: { color: 'rgba(148, 163, 184, 0.18)' } },
      axisTick: { show: false },
      axisLabel: { color: '#7a8aa1', fontSize: 11, margin: 12 }
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: '#7a8aa1', fontSize: 11 },
      splitLine: {
        lineStyle: { color: 'rgba(148, 163, 184, 0.1)', type: 'dashed' }
      }
    },
    series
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
  () => [props.dates, props.series, props.state],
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
