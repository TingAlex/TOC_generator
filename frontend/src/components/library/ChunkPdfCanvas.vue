<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import PdfSpreadViewer from '../common/PdfSpreadViewer.vue'
import ChunkFloatingBar from './ChunkFloatingBar.vue'
import {
  bboxToNorm,
  CHUNK_TYPE_META,
  computeFloatingBarPosition,
  intersectRatio,
  normToBbox,
  type FloatingBarCoords,
  type NormBox,
  type RectBox,
} from '../../lib/chunkBoxGeometry'
import { libraryApi } from '../../lib/libraryApi'
import type { ChunkAtom, LogicalChunkItem, LogicalChunkType } from '../../lib/libraryTypes'

const CORNER_DIRS = ['nw', 'ne', 'se', 'sw'] as const
const EDGE_DIRS = ['n', 'e', 's', 'w'] as const

const props = defineProps<{
  bookKey: string
  blockId: string
  pageCount: number
  chunks: LogicalChunkItem[]
  atoms: ChunkAtom[]
  currentPage: number
  perScreen: number
  step: number
  zoom: number
  fitWidth: boolean
  mode: 'box' | 'browse'
  showAtoms: boolean
  hideNoise: boolean
  drawMode: 'none' | 'new-chunk' | 'add-region'
  selectedChunkIds: string[]
  activeRegionIdx: number
  selectedAtomIds: number[]
  hoveredChunkId: string | null
  flashChunkId: string | null
  canPrevBlock: boolean
  canNextBlock: boolean
}>()

const emit = defineEmits<{
  'update:page': [page: number]
  'update:perScreen': [n: number]
  'update:step': [n: number]
  'update:zoom': [v: number]
  'update:fitWidth': [v: boolean]
  'prev-block': []
  'next-block': []
  'select-chunk-piece': [chunkId: string, regionIdx: number, multi: boolean]
  'hover-chunk': [chunkId: string | null]
  'toggle-atom': [atomId: number, multi: boolean]
  'marquee-atoms': [atomIds: number[], replace: boolean, subtract: boolean]
  'marquee-chunks': [chunkIds: string[]]
  'manual-draw': [relPage: number, bboxNorm: [number, number, number, number]]
  'commit-region-resize': [chunkId: string, regionIdx: number, bboxNorm: [number, number, number, number]]
  'clear-selection': []
  'clear-atoms': []
  'create-from-atoms': [chunkType: LogicalChunkType]
  'append-to-chunk': []
  'update-chunk-type': [chunkId: string, chunkType: LogicalChunkType]
  'confirm-chunk': [chunkId: string]
  'toggle-add-region': []
  'delete-region': [chunkId: string, regionIdx: number]
  'delete-chunk': [chunkId: string]
  'merge-selected': []
}>()

const hostRef = ref<HTMLElement | null>(null)
const marqueeState = ref<{ page: number; left: number; top: number; width: number; height: number } | null>(null)
const floatingCoords = ref<FloatingBarCoords | null>(null)
const isScrolling = ref(false)
const liveDrag = ref<{ key: string; draft: NormBox; orig: NormBox } | null>(null)

let activeGestureCancel: (() => void) | null = null
let suppressNextClick = false
let suppressTimer: number | null = null
let scrollTimer: number | null = null
let resizeObserver: ResizeObserver | null = null

function cancelGesture() {
  if (activeGestureCancel) {
    const fn = activeGestureCancel
    activeGestureCancel = null
    fn()
  }
}

function suppressClickBriefly() {
  suppressNextClick = true
  if (suppressTimer !== null) window.clearTimeout(suppressTimer)
  suppressTimer = window.setTimeout(() => {
    suppressNextClick = false
    suppressTimer = null
  }, 150)
}

function consumeSuppressedClick(): boolean {
  if (!suppressNextClick) return false
  suppressNextClick = false
  if (suppressTimer !== null) {
    window.clearTimeout(suppressTimer)
    suppressTimer = null
  }
  return true
}

const pageItems = computed(() =>
  Array.from({ length: Math.max(1, props.pageCount) }, (_, i) => ({ relPage: i + 1 })),
)

const spreadIndex = computed({
  get: () => Math.max(0, Math.min(pageItems.value.length - 1, props.currentPage - 1)),
  set: (idx: number) => emit('update:page', idx + 1),
})

const selectedChunkIdSet = computed(() => new Set(props.selectedChunkIds))
const selectedAtomIdSet = computed(() => new Set(props.selectedAtomIds))

const selectedChunks = computed(() =>
  props.chunks.filter((c) => selectedChunkIdSet.value.has(c.chunk_id)),
)

const activeSingleChunkId = computed(() => {
  if (props.mode !== 'box' || props.drawMode !== 'none' || props.selectedAtomIds.length > 0) return null
  return props.selectedChunkIds.length === 1 ? props.selectedChunkIds[0] : null
})

interface ChunkPiece {
  chunk: LogicalChunkItem
  regionIdx: number
  pieceNo: number
  pieceTotal: number
  box: NormBox
}

const piecesByPage = computed(() => {
  const map = new Map<number, ChunkPiece[]>()
  for (const ch of props.chunks) {
    if (props.hideNoise && ch.chunk_type === 'noise' && !selectedChunkIdSet.value.has(ch.chunk_id)) continue
    const total = ch.regions.length
    ch.regions.forEach((reg, regionIdx) => {
      const p = Number(reg.rel_page) || 1
      const list = map.get(p) || []
      list.push({
        chunk: ch,
        regionIdx,
        pieceNo: regionIdx + 1,
        pieceTotal: total,
        box: bboxToNorm(reg.bbox_norm),
      })
      map.set(p, list)
    })
  }
  return map
})

const atomsByPage = computed(() => {
  const map = new Map<number, ChunkAtom[]>()
  for (const a of props.atoms) {
    const p = Number(a.rel_page) || 1
    const list = map.get(p) || []
    list.push(a)
    map.set(p, list)
  }
  return map
})

function pieceKey(cid: string, rIdx: number) {
  return `${cid}::${rIdx}`
}

function isPieceResizeActive(cid: string, rIdx: number) {
  return activeSingleChunkId.value === cid && props.activeRegionIdx === rIdx
}

function pieceStyle(pc: ChunkPiece) {
  const k = pieceKey(pc.chunk.chunk_id, pc.regionIdx)
  const box = liveDrag.value?.key === k ? liveDrag.value.draft : pc.box
  const color = CHUNK_TYPE_META[pc.chunk.chunk_type]?.color || '#64748b'
  return {
    left: `${box.x * 100}%`,
    top: `${box.y * 100}%`,
    width: `${box.w * 100}%`,
    height: `${box.h * 100}%`,
    '--ctype': color,
  }
}

function atomBoxStyle(a: ChunkAtom) {
  const b = bboxToNorm(a.bbox_norm)
  return {
    left: `${b.x * 100}%`,
    top: `${b.y * 100}%`,
    width: `${b.w * 100}%`,
    height: `${b.h * 100}%`,
  }
}

function atomColorClass(a: ChunkAtom) {
  if (a.label === 'paragraph_title' || a.label === 'doc_title') return 'kind-title'
  if (a.label === 'aside_text' || a.label === 'vision_footnote') return 'kind-aside'
  if (a.label === 'formula' || a.label === 'display_formula') return 'kind-formula'
  if (a.label === 'image' || a.label === 'table' || a.label === 'figure_title') return 'kind-media'
  return ''
}

function pageUrl(relPage: number) {
  if (!props.bookKey || !props.blockId) return ''
  return libraryApi.blockPageUrl(props.bookKey, props.blockId, relPage, 160)
}

function onPieceClick(pc: ChunkPiece, e: MouseEvent) {
  if (consumeSuppressedClick()) return
  emit('select-chunk-piece', pc.chunk.chunk_id, pc.regionIdx, e.shiftKey || e.ctrlKey || e.metaKey)
}

function onAtomClick(a: ChunkAtom, e: MouseEvent) {
  if (consumeSuppressedClick()) return
  emit('toggle-atom', a.id, e.shiftKey || e.ctrlKey || e.metaKey)
}

function startResizeOrMove(mode: string, pc: ChunkPiece, e: PointerEvent) {
  if (!e.isPrimary || ((e.pointerType === 'mouse' || e.pointerType === 'pen') && e.button !== 0)) return
  const targetEl = e.currentTarget as HTMLElement
  const frame = targetEl.closest('.book-page-frame') as HTMLElement | null
  if (!frame) return
  e.preventDefault()
  e.stopPropagation()

  cancelGesture()

  const activePointerId = e.pointerId
  const frameRect = frame.getBoundingClientRect()
  const fw = frameRect.width || frame.clientWidth || 1
  const fh = frameRect.height || frame.clientHeight || 1
  const minW = Math.max(12 / fw, 0.008)
  const minH = Math.max(10 / fh, 0.008)
  const sx = e.clientX
  const sy = e.clientY
  const orig: NormBox = { ...pc.box }
  const key = pieceKey(pc.chunk.chunk_id, pc.regionIdx)

  liveDrag.value = { key, draft: { ...orig }, orig }
  let latestEv: PointerEvent | null = null
  let rafId = 0
  let finished = false

  try {
    targetEl.setPointerCapture(activePointerId)
  } catch {}

  const applyDelta = (clientX: number, clientY: number) => {
    const dx = (clientX - sx) / fw
    const dy = (clientY - sy) / fh
    let { x, y, w, h } = orig
    if (mode === 'move') {
      x = Math.max(0, Math.min(1 - w, orig.x + dx))
      y = Math.max(0, Math.min(1 - h, orig.y + dy))
    } else {
      if (mode.includes('e')) w = Math.max(minW, Math.min(1 - x, orig.w + dx))
      if (mode.includes('s')) h = Math.max(minH, Math.min(1 - y, orig.h + dy))
      if (mode.includes('w')) {
        const nx = Math.max(0, Math.min(orig.x + orig.w - minW, orig.x + dx))
        w = orig.x + orig.w - nx
        x = nx
      }
      if (mode.includes('n')) {
        const ny = Math.max(0, Math.min(orig.y + orig.h - minH, orig.y + dy))
        h = orig.y + orig.h - ny
        y = ny
      }
    }
    if (liveDrag.value) {
      liveDrag.value.draft = { x: +x.toFixed(5), y: +y.toFixed(5), w: +w.toFixed(5), h: +h.toFixed(5) }
    }
  }

  const cleanup = () => {
    if (rafId) {
      window.cancelAnimationFrame(rafId)
      rafId = 0
    }
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('pointerup', onUp)
    window.removeEventListener('pointercancel', onCancel)
    targetEl.removeEventListener('lostpointercapture', onCancel)
    try {
      if (targetEl.hasPointerCapture?.(activePointerId)) targetEl.releasePointerCapture(activePointerId)
    } catch {}
    if (activeGestureCancel === forceCancel) activeGestureCancel = null
  }

  const forceCancel = () => {
    if (finished) return
    finished = true
    cleanup()
    liveDrag.value = null
  }
  activeGestureCancel = forceCancel

  const onMove = (ev: PointerEvent) => {
    if (finished || ev.pointerId !== activePointerId) return
    latestEv = ev
    if (!rafId) {
      rafId = window.requestAnimationFrame(() => {
        rafId = 0
        if (!finished && latestEv) applyDelta(latestEv.clientX, latestEv.clientY)
      })
    }
  }

  const onCancel = (ev: PointerEvent) => {
    if (finished || ev.pointerId !== activePointerId) return
    if (ev.type === 'lostpointercapture' && ev.target !== targetEl) return
    forceCancel()
  }

  const onUp = (ev: PointerEvent) => {
    if (finished || ev.pointerId !== activePointerId) return
    finished = true
    applyDelta(ev.clientX, ev.clientY)
    const finalDraft = liveDrag.value?.draft ? { ...liveDrag.value.draft } : null
    cleanup()
    liveDrag.value = null
    suppressClickBriefly()
    if (!finalDraft) return
    const movedPx = Math.max(
      Math.abs((finalDraft.x - orig.x) * fw),
      Math.abs((finalDraft.y - orig.y) * fh),
      Math.abs((finalDraft.w - orig.w) * fw),
      Math.abs((finalDraft.h - orig.h) * fh),
    )
    if (movedPx >= 2) {
      emit('commit-region-resize', pc.chunk.chunk_id, pc.regionIdx, normToBbox(finalDraft))
      nextTick(() => recomputeFloatingCoords())
    }
  }

  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', onUp)
  window.addEventListener('pointercancel', onCancel)
  targetEl.addEventListener('lostpointercapture', onCancel)
}

function onFramePointerDown(relPage: number, e: PointerEvent) {
  if (props.mode !== 'box') return
  if (!e.isPrimary || ((e.pointerType === 'mouse' || e.pointerType === 'pen') && e.button !== 0)) return
  const target = e.target as HTMLElement
  if (target.closest('.reframe-handle, .resize-edge, .reframe-move-grip, .book-floating-bar, button, input, select')) return

  cancelGesture()

  const frame = e.currentTarget as HTMLElement
  const activePointerId = e.pointerId
  const startClientX = e.clientX
  const startClientY = e.clientY
  let dragging = false
  let finished = false
  let sx = 0
  let sy = 0

  const updateRect = (clientX: number, clientY: number) => {
    const rect = frame.getBoundingClientRect()
    const cx = Math.max(0, Math.min(rect.width, clientX - rect.left))
    const cy = Math.max(0, Math.min(rect.height, clientY - rect.top))
    marqueeState.value = {
      page: relPage,
      left: Math.min(sx, cx),
      top: Math.min(sy, cy),
      width: Math.abs(cx - sx),
      height: Math.abs(cy - sy),
    }
  }

  const cleanup = () => {
    if (finished) return
    finished = true
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('pointerup', onUp)
    window.removeEventListener('pointercancel', onCancel)
    frame.removeEventListener('lostpointercapture', onCancel)
    try {
      if (frame.hasPointerCapture?.(activePointerId)) frame.releasePointerCapture(activePointerId)
    } catch {}
    if (activeGestureCancel === forceCancel) activeGestureCancel = null
  }

  const forceCancel = () => {
    cleanup()
    marqueeState.value = null
  }
  activeGestureCancel = forceCancel

  const onMove = (ev: PointerEvent) => {
    if (finished || ev.pointerId !== activePointerId) return
    if (!dragging) {
      if (Math.hypot(ev.clientX - startClientX, ev.clientY - startClientY) < 6) return
      dragging = true
      const rect = frame.getBoundingClientRect()
      sx = Math.max(0, Math.min(rect.width, startClientX - rect.left))
      sy = Math.max(0, Math.min(rect.height, startClientY - rect.top))
      try {
        frame.setPointerCapture(activePointerId)
      } catch {}
    }
    updateRect(ev.clientX, ev.clientY)
  }

  const onCancel = (ev: PointerEvent) => {
    if (ev.pointerId !== activePointerId) return
    if (ev.type === 'lostpointercapture' && ev.target !== frame) return
    forceCancel()
  }

  const onUp = (ev: PointerEvent) => {
    if (finished || ev.pointerId !== activePointerId) return
    const wasDragging = dragging
    const rect = frame.getBoundingClientRect()
    if (wasDragging) updateRect(ev.clientX, ev.clientY)
    cleanup()
    const m = marqueeState.value
    marqueeState.value = null
    if (!wasDragging) {
      if (!target.closest('.plusl-box, .chunk-piece')) {
        emit('clear-selection')
      }
      return
    }
    suppressClickBriefly()
    if (!m || m.width < 12 || m.height < 12) return

    const rw = rect.width || 1
    const rh = rect.height || 1
    const rawNorm: NormBox = {
      x: +(m.left / rw).toFixed(5),
      y: +(m.top / rh).toFixed(5),
      w: +(m.width / rw).toFixed(5),
      h: +(m.height / rh).toFixed(5),
    }

    if (props.drawMode === 'new-chunk' || props.drawMode === 'add-region') {
      emit('manual-draw', relPage, normToBbox(rawNorm))
      return
    }

    if (props.showAtoms) {
      const hitAtoms = (atomsByPage.value.get(relPage) || []).filter(
        (a) => intersectRatio(rawNorm, bboxToNorm(a.bbox_norm)) >= 0.3,
      )
      if (hitAtoms.length) {
        emit('marquee-atoms', hitAtoms.map((a) => a.id), !ev.shiftKey && !ev.altKey, ev.altKey)
        return
      }
    }

    const hitChunkIds = Array.from(
      new Set(
        (piecesByPage.value.get(relPage) || [])
          .filter((pc) => intersectRatio(rawNorm, pc.box) >= 0.25)
          .map((pc) => pc.chunk.chunk_id),
      ),
    )
    if (hitChunkIds.length) {
      emit('marquee-chunks', hitChunkIds)
    }
  }

  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', onUp)
  window.addEventListener('pointercancel', onCancel)
  frame.addEventListener('lostpointercapture', onCancel)
}

const showFloatingBar = computed(() => {
  if (props.mode !== 'box' || marqueeState.value || isScrolling.value || liveDrag.value) return false
  return props.selectedAtomIds.length > 0 || props.selectedChunkIds.length > 0
})

function recomputeFloatingCoords() {
  const host = hostRef.value
  if (!host || !showFloatingBar.value) {
    floatingCoords.value = null
    return
  }
  const hostRect = host.getBoundingClientRect()
  if (!hostRect.width || !hostRect.height) {
    floatingCoords.value = null
    return
  }
  const selector = props.selectedAtomIds.length > 0 ? '.plusl-box.picked' : '.chunk-piece.selected'
  const els = Array.from(host.querySelectorAll(selector)) as HTMLElement[]
  const visibleRects: RectBox[] = els
    .map((el) => {
      const r = el.getBoundingClientRect()
      return { left: r.left - hostRect.left, top: r.top - hostRect.top, width: r.width, height: r.height }
    })
    .filter((r) => r.width > 0 && r.height > 0 && r.top + r.height > 0 && r.top < hostRect.height)

  if (!visibleRects.length) {
    floatingCoords.value = { left: Math.max(10, Math.round((hostRect.width - 360) / 2)), top: 48, placement: 'pinned' }
    return
  }
  const anchor = visibleRects[visibleRects.length - 1]
  const barW = props.selectedAtomIds.length > 0 ? 390 : selectedChunks.value.length >= 2 ? 260 : 380
  floatingCoords.value = computeFloatingBarPosition(anchor, visibleRects, hostRect.width, hostRect.height, barW, 40)
}

watch(
  [
    showFloatingBar,
    () => props.selectedAtomIds.length,
    () => props.selectedChunkIds.length,
    () => props.activeRegionIdx,
    () => props.currentPage,
    () => props.perScreen,
    () => props.zoom,
    () => props.blockId,
  ],
  () => nextTick(() => recomputeFloatingCoords()),
  { immediate: true },
)

function onContainerScroll() {
  isScrolling.value = true
  if (scrollTimer !== null) window.clearTimeout(scrollTimer)
  scrollTimer = window.setTimeout(() => {
    isScrolling.value = false
    nextTick(() => recomputeFloatingCoords())
  }, 140)
}

onMounted(() => {
  const host = hostRef.value
  if (host && typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(() => recomputeFloatingCoords())
    resizeObserver.observe(host)
  }
  host?.addEventListener('scroll', onContainerScroll, true)
})

onBeforeUnmount(() => {
  cancelGesture()
  resizeObserver?.disconnect()
  hostRef.value?.removeEventListener('scroll', onContainerScroll, true)
  if (scrollTimer !== null) window.clearTimeout(scrollTimer)
  if (suppressTimer !== null) window.clearTimeout(suppressTimer)
})
</script>

<template>
  <div
    ref="hostRef"
    class="chunk-pdf-host"
    :class="{ 'drawing-manual': mode === 'box' && drawMode !== 'none' }"
  >
    <div v-if="drawMode !== 'none'" class="continuous-draw-banner">
      {{
        drawMode === 'new-chunk'
          ? '✏️ 正在手动画新逻辑组块：在 PDF 页面上按住拖拽框选（按 Esc 退出）'
          : '✏️ 正在为当前组块补画新区域：在 PDF 页面上按住拖拽框选（按 Esc 退出）'
      }}
    </div>

    <PdfSpreadViewer
      :items="pageItems"
      :current-index="spreadIndex"
      :per-screen="perScreen"
      :step="step"
      :zoom="zoom"
      :fit-mode="fitWidth"
      :can-prev-block="canPrevBlock"
      :can-next-block="canNextBlock"
      @update:current-index="(i) => (spreadIndex = i)"
      @update:per-screen="(v) => emit('update:perScreen', v)"
      @update:step="(v) => emit('update:step', v)"
      @update:zoom="(v) => emit('update:zoom', v)"
      @update:fit-mode="(v) => emit('update:fitWidth', v)"
      @prev-block="emit('prev-block')"
      @next-block="emit('next-block')"
    >
      <template #page="{ item, slotWidth }">
        <div
          :key="`${bookKey}-${blockId}-${item.relPage}`"
          class="book-page-frame"
          :class="{ 'box-mode': mode === 'box' }"
          :style="{ width: `${slotWidth}px`, cursor: mode === 'box' && drawMode !== 'none' ? 'crosshair' : undefined }"
          :data-rel-page="item.relPage"
          @pointerdown="onFramePointerDown(item.relPage, $event)"
        >
          <div class="book-page-label">
            块内 P.{{ item.relPage }}
            <span v-if="piecesByPage.get(item.relPage)?.length" class="book-page-count">
              · {{ piecesByPage.get(item.relPage)?.length }} 框
            </span>
          </div>
          <img
            :src="pageUrl(item.relPage)"
            :alt="`块内第 ${item.relPage} 页`"
            draggable="false"
          />

          <!-- Layer 1: OCR Atom Boxes -->
          <template v-if="showAtoms">
            <div
              v-for="a in atomsByPage.get(item.relPage) || []"
              :key="`atom-${a.id}`"
              class="plusl-box"
              :class="[atomColorClass(a), { picked: selectedAtomIdSet.has(a.id) }]"
              :data-atom-id="a.id"
              :title="`#${a.id} ${a.label}: ${a.text.slice(0, 60)}`"
              :style="atomBoxStyle(a)"
              @click.stop="onAtomClick(a, $event)"
            >
              <span class="plusl-box-tag">#{{ a.id }} {{ a.label }}</span>
            </div>
          </template>

          <!-- Layer 2: Interactive Logical Chunk Region Boxes -->
          <div
            v-for="pc in piecesByPage.get(item.relPage) || []"
            :key="`${pc.chunk.chunk_id}-${pc.regionIdx}`"
            class="chunk-piece"
            :class="{
              selected: selectedChunkIdSet.has(pc.chunk.chunk_id),
              'sibling-hover': hoveredChunkId === pc.chunk.chunk_id,
              'resize-active': isPieceResizeActive(pc.chunk.chunk_id, pc.regionIdx),
              dragging: liveDrag?.key === pieceKey(pc.chunk.chunk_id, pc.regionIdx),
              flash: flashChunkId === pc.chunk.chunk_id,
              'is-noise': pc.chunk.chunk_type === 'noise',
              'needs-review': pc.chunk.review_status === 'needs_review',
            }"
            :data-chunk-id="pc.chunk.chunk_id"
            :data-region-idx="pc.regionIdx"
            :style="pieceStyle(pc)"
            @mouseenter="emit('hover-chunk', pc.chunk.chunk_id)"
            @mouseleave="emit('hover-chunk', null)"
            @click.stop="onPieceClick(pc, $event)"
          >
            <span class="unit-piece-badges">
              <span class="unit-piece-badge" :style="{ background: CHUNK_TYPE_META[pc.chunk.chunk_type]?.color || '#64748b' }">
                {{ CHUNK_TYPE_META[pc.chunk.chunk_type]?.label || pc.chunk.chunk_type }}
                <template v-if="pc.chunk.label"> · {{ pc.chunk.label.slice(0, 10) }}</template>
                <template v-if="pc.pieceTotal > 1"> ({{ pc.pieceNo }}/{{ pc.pieceTotal }})</template>
              </span>
              <span v-if="pc.chunk.review_status === 'confirmed'" class="chunk-badge-ok">✓</span>
              <span v-else-if="pc.chunk.review_status === 'needs_review'" class="chunk-badge-warn">!</span>
              <span v-else-if="pc.chunk.review_status === 'edited'" class="chunk-badge-edit">✎</span>
            </span>

            <template v-if="isPieceResizeActive(pc.chunk.chunk_id, pc.regionIdx)">
              <div
                v-for="dir in EDGE_DIRS"
                :key="`e-${dir}`"
                class="resize-edge"
                :class="dir"
                :data-dir="dir"
                @pointerdown.stop="startResizeOrMove(dir, pc, $event)"
              />
              <div
                v-for="dir in CORNER_DIRS"
                :key="`c-${dir}`"
                class="reframe-handle"
                :class="dir"
                :data-dir="dir"
                @pointerdown.stop="startResizeOrMove(dir, pc, $event)"
              />
              <span
                class="reframe-move-grip"
                title="拖动整体移动边框"
                data-role="reframe-move-grip"
                @pointerdown.stop="startResizeOrMove('move', pc, $event)"
              >
                ✥
              </span>
            </template>
          </div>

          <!-- Marquee / Draw Preview Rect -->
          <div
            v-if="marqueeState && marqueeState.page === item.relPage"
            class="marquee-rect"
            :style="{
              left: `${marqueeState.left}px`,
              top: `${marqueeState.top}px`,
              width: `${marqueeState.width}px`,
              height: `${marqueeState.height}px`,
            }"
          />
        </div>
      </template>
    </PdfSpreadViewer>

    <ChunkFloatingBar
      :visible="showFloatingBar"
      :coords="floatingCoords"
      :selected-atom-count="selectedAtomIds.length"
      :selected-chunks="selectedChunks"
      :active-region-idx="activeRegionIdx"
      :draw-mode="drawMode"
      @create-from-atoms="(t) => emit('create-from-atoms', t)"
      @append-to-chunk="emit('append-to-chunk')"
      @clear-atoms="emit('clear-atoms')"
      @update-chunk-type="(cid, t) => emit('update-chunk-type', cid, t)"
      @confirm-chunk="(cid) => emit('confirm-chunk', cid)"
      @toggle-add-region="emit('toggle-add-region')"
      @delete-region="(cid, rIdx) => emit('delete-region', cid, rIdx)"
      @delete-chunk="(cid) => emit('delete-chunk', cid)"
      @merge-selected="emit('merge-selected')"
      @clear-chunks="emit('clear-selection')"
    />
  </div>
</template>
