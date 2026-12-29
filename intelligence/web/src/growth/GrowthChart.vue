<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, watch } from 'vue'
import { init, use, type ECharts } from 'echarts/core'
import { LineChart, RadarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, RadarComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { date, percent, type Summary } from './types'
use([LineChart, RadarChart, GridComponent, TooltipComponent, RadarComponent, CanvasRenderer])
const props = defineProps<{ dimensions?: Record<string, number>; series?: Summary[] }>()
const emit = defineEmits<{ open: [id: string] }>()
const el = ref<HTMLDivElement>()
let chart: ECharts | undefined
let observer: ResizeObserver
function draw() {
  if (!chart) return
  const data = props.series || []
  const dims = Object.entries(props.dimensions || {})
  const common = {
    animation: false,
    color: ['#117864'],
    textStyle: { fontFamily: 'Microsoft YaHei, sans-serif' },
  }
  if (props.dimensions) {
    chart.setOption(
      {
        ...common,
        radar: {
          radius: '59%',
          center: ['50%', '51%'],
          splitNumber: 4,
          axisName: { color: '#526d64', fontSize: 11 },
          nameGap: 7,
          indicator: dims.map(([key, v]) => ({
            name: key.replace(/(.{4})(?=.)/g, '$1\n') + '\n' + v,
            max: 100,
          })),
          splitArea: { areaStyle: { color: ['#fafdfc', '#f2f9f6'] } },
          splitLine: { lineStyle: { color: '#d8e9e2' } },
          axisLine: { lineStyle: { color: '#d8e9e2' } },
        },
        series: [
          {
            type: 'radar',
            symbolSize: 6,
            areaStyle: { color: '#42b69250' },
            data: [{ value: dims.map((x) => x[1]) }],
          },
        ],
      },
      true,
    )
  } else {
    chart.setOption(
      {
        ...common,
        grid: { left: 35, right: 20, top: 22, bottom: 32 },
        tooltip: {
          trigger: 'axis',
          renderMode: 'richText',
          formatter: (p: { dataIndex: number }[]) => {
            const r = data[p[0].dataIndex]
            return `${date(r.completed_at)}\n得分 ${r.score}   覆盖率 ${percent(r.coverage)}`
          },
        },
        xAxis: {
          type: 'category',
          boundaryGap: false,
          data: data.map((r) => date(r.completed_at).slice(5, 10)),
          axisTick: { show: false },
          axisLine: { show: false },
          axisLabel: { hideOverlap: true, color: '#728981' },
        },
        yAxis: {
          type: 'value',
          min: 0,
          max: 100,
          interval: 25,
          axisLabel: { color: '#728981' },
          splitLine: { lineStyle: { type: 'dashed', color: '#ddeae6' } },
        },
        series: [
          {
            type: 'line',
            symbol: 'circle',
            symbolSize: 9,
            lineStyle: { width: 3 },
            areaStyle: {
              color: {
                type: 'linear',
                x: 0,
                y: 0,
                x2: 0,
                y2: 1,
                colorStops: [
                  { offset: 0, color: '#78c9af66' },
                  { offset: 1, color: '#78c9af05' },
                ],
              },
            },
            data: data.map((r) => r.score),
          },
        ],
      },
      true,
    )
  }
}
onMounted(() => {
  chart = init(el.value!)
  chart.on('click', (p) => {
    const r = props.series?.[p.dataIndex]
    if (r) emit('open', r.public_id)
  })
  observer = new ResizeObserver(() => chart?.resize())
  observer.observe(el.value!)
  draw()
})
watch(() => [props.dimensions, props.series], draw)
onBeforeUnmount(() => {
  observer?.disconnect()
  chart?.dispose()
})
</script>
<template>
  <div
    ref="el"
    style="height: 245px; width: 100%"
    role="img"
    :aria-label="dimensions ? '能力雷达图' : '同类面试得分趋势'"
  />
</template>
