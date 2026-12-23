<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = withDefaults(
  defineProps<{
    items: any[]
    currentIndex?: number
    perScreen?: number
    step?: number
    zoom?: number
    fitMode?: boolean
    pageWidth?: number
    pageHeight?: number
    fitStrategy?: 'contain' | 'width'
    wheelPaging?: boolean
    fitLabel?: string
    gap?: number
    perScreenOptions?: number[]
    stepOptions?: number[]
    pageLabelFn?: (item: any, index: number) => string
    canPrevBlock?: boolean
    canNextBlock?: boolean
  }>(),
  {
    currentIndex: 0,
    perScreen: 2,
    step: 1,
    zoom: 100,
    fitMode: true,
    pageWidth: 794,
    pageHeight: 1123,
    fitStrategy: 'width',
    wheelPaging: true,
    fitLabel: '适应宽度',
    gap: 16,
    perScreenOptions: () => [1, 2, 3],
    stepOptions: () => [1, 2],
    canPrevBlock: false,
    canNextBlock: false,
  },
)

const emit = defineEmits<{
  'update:currentIndex': [value: number]
  'update:perScreen': [value: number]
  'update:step': [value: number]
  'update:zoom': [value: number]
  'update:fitMode': [value: boolean]
  'prev-block': []
  'next-block': []
}>()

const stageRef = ref<HTMLElement | null>(null)
const stageWidth = ref(920)
const stageHeight = ref(680)
let resizeObserver: ResizeObserver | null = null
let wheelAcc = 0
let wheelLockUntil = 0
let wheelResetTimer: number | null = null

const safePerScreen = computed(() => Math.max(1, props.perScreen || 2))
const safeStep = computed(() => Math.max(1, props.step || 1))
const totalCount = computed(() => props.items.length)
const maxStart = computed(() => Math.max(0, totalCount.value - safePerScreen.value))
const clampedStart = computed(() => Math.max(0, Math.min(props.currentIndex || 0, maxStart.value)))

watch([totalCount, safePerScreen], () => {
  if ((props.currentIndex || 0) !== clampedStart.value) {
    emit('update:currentIndex', clampedStart.value)
  }
})

const visibleEntries = computed(() => {
  const start = clampedStart.value
  const end = Math.min(totalCount.value, start + safePerScreen.value)
  const list: Array<{ item: any; index: number }> = []
  for (let i = start; i < end; i++) {
    list.push({ item: props.items[i], index: i })
  }
  return list
})

const canPrev = computed(() => clampedStart.value > 0)
const canNext = computed(() => clampedStart.value < maxStart.value)

const layoutMetrics = computed(() => {
  const cols = Math.max(1, visibleEntries.value.length || safePerScreen.value)
  const gapPx = props.gap ?? 16
  const availW = Math.max(180, stageWidth.value - 56)
  const availH = Math.max(220, stageHeight.value - 28)

  if (props.pageHeight > 0 && props.fitStrategy === 'contain') {
    const scaleByW = (availW - gapPx * (cols - 1)) / (props.pageWidth * cols)
    const scaleByH = availH / props.pageHeight
    const fitScale = Math.max(0.22, Math.min(scaleByW, scaleByH, 1.2))
    const scale =
      props.fitMode !== false
        ? fitScale
        : Math.max(0.25, Math.min(2.2, fitScale * ((props.zoom || 100) / 100)))
    return { slotWidth: Math.round(props.pageWidth * scale) }
  }

  const widthMap: Record<number, number> = { 1: 760, 2: 520, 3: 360 }
  const targetCols = safePerScreen.value
  const baseW = widthMap[targetCols] || 520
  const fitW = Math.max(200, Math.round((availW - gapPx * Math.max(0, targetCols - 1)) / Math.max(1, targetCols)))
  const chosenBase = props.fitMode !== false ? fitW : Math.min(baseW, fitW)
  const slotWidth = Math.round((chosenBase * (props.zoom || 100)) / 100)
  return { slotWidth }
})

const rangeLabel = computed(() => {
  if (!totalCount.value) return '0 / 0 页'
  const startNo = clampedStart.value + 1
  const endNo = Math.min(totalCount.value, clampedStart.value + safePerScreen.value)
  return startNo === endNo ? `第 ${startNo} / ${totalCount.value} 页` : `第 ${startNo}–${endNo} / ${totalCount.value} 页`
})

function stepBy(delta: number) {
  const next = Math.max(0, Math.min(maxStart.value, clampedStart.value + delta))
  if (next !== clampedStart.value) {
    emit('update:currentIndex', next)
  }
}

function changeZoom(delta: number) {
  const base = props.zoom || 100
  const next = Math.max(50, Math.min(220, base + delta))
  emit('update:fitMode', false)
  emit('update:zoom', next)
}

function toggleFit() {
  const next = !(props.fitMode !== false)
  emit('update:fitMode', next)
  if (next) emit('update:zoom', 100)
}

function onStageWheel(e: WheelEvent) {
  if (e.ctrlKey || e.metaKey) {
    e.preventDefault()
    changeZoom(e.deltaY < 0 ? 15 : -15)
    return
  }
  if (!props.wheelPaging) return
  const isHorizontal = Math.abs(e.deltaX) > Math.abs(e.deltaY)
  if (!isHorizontal) return
  e.preventDefault()
  if (totalCount.value <= safePerScreen.value) return
  const now = performance.now()
  if (now < wheelLockUntil) {
    wheelAcc = 0
    return
  }
  wheelAcc += e.deltaX
  if (wheelResetTimer) window.clearTimeout(wheelResetTimer)
  wheelResetTimer = window.setTimeout(() => { wheelAcc = 0 }, 160)
  if (Math.abs(wheelAcc) >= 24) {
    const dir = wheelAcc > 0 ? 1 : -1
    wheelAcc = 0
    wheelLockUntil = now + 220
    stepBy(dir * safeStep.value)
  }
}

function measureStage() {
  if (!stageRef.value) return
  const w = stageRef.value.clientWidth
  const h = stageRef.value.clientHeight
  if (w > 0) stageWidth.value = w
  if (h > 0) stageHeight.value = h
}

onMounted(() => {
  measureStage()
  if (stageRef.value && typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(() => measureStage())
    resizeObserver.observe(stageRef.value)
  }
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  if (wheelResetTimer) window.clearTimeout(wheelResetTimer)
})
</script>

<template>
  <div class="spread-viewer">
    <div class="spread-toolbar">
      <div class="spread-toolbar-grp">
        <button
          type="button"
          class="mini-btn"
          :disabled="!canPrevBlock"
          title="上一章节块"
          @click="emit('prev-block')"
        >
          ⏮ 上一节
        </button>
        <button type="button" class="mini-btn" :disabled="!canPrev" @click="stepBy(-safeStep)">
          ◀ 上页
        </button>
        <span class="spread-range">{{ rangeLabel }}</span>
        <button type="button" class="mini-btn" :disabled="!canNext" @click="stepBy(safeStep)">
          下页 ▶
        </button>
        <button
          type="button"
          class="mini-btn"
          :disabled="!canNextBlock"
          title="下一章节块"
          @click="emit('next-block')"
        >
          下一节 ⏭
        </button>
      </div>

      <div class="spread-toolbar-grp">
        <span class="spread-label">同屏</span>
        <button
          v-for="n in perScreenOptions"
          :key="n"
          type="button"
          class="mini-btn"
          :class="{ active: safePerScreen === n }"
          @click="emit('update:perScreen', n)"
        >
          {{ n }}页
        </button>
        <span class="spread-sep" />
        <span class="spread-label">步进</span>
        <button
          v-for="s in stepOptions"
          :key="s"
          type="button"
          class="mini-btn"
          :class="{ active: safeStep === s }"
          @click="emit('update:step', s)"
        >
          {{ s }}
        </button>
        <span class="spread-sep" />
        <button type="button" class="mini-btn" @click="changeZoom(-15)">－</button>
        <span class="spread-zoom">{{ fitMode ? '自适应' : zoom + '%' }}</span>
        <button type="button" class="mini-btn" @click="changeZoom(15)">＋</button>
        <button type="button" class="mini-btn" :class="{ active: fitMode }" @click="toggleFit">
          {{ fitLabel }}
        </button>
      </div>
    </div>

    <div ref="stageRef" class="spread-stage" @wheel="onStageWheel">
      <div class="spread-row" :style="{ gap: gap + 'px' }">
        <div
          v-for="entry in visibleEntries"
          :key="entry.index"
          class="spread-slot"
        >
          <slot name="page" :item="entry.item" :index="entry.index" :slot-width="layoutMetrics.slotWidth" />
        </div>
      </div>
    </div>
  </div>
</template>
