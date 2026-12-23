import type { LogicalChunkType } from './libraryTypes'

export interface NormBox {
  x: number
  y: number
  w: number
  h: number
}

export interface RectBox {
  left: number
  top: number
  width: number
  height: number
}

export interface FloatingBarCoords {
  left: number
  top: number
  placement: 'above' | 'below' | 'right' | 'left' | 'pinned'
}

export const CHUNK_TYPE_META: Record<LogicalChunkType, { label: string; color: string }> = {
  worked_example: { label: '例题', color: '#4f8df5' },
  inline_demo: { label: '随堂示例', color: '#38bdf8' },
  variant_problem: { label: '变式题', color: '#a78bfa' },
  exercise: { label: '练习题', color: '#8b5cf6' },
  concept_explain: { label: '知识点讲解', color: '#34d399' },
  concept_theorem: { label: '定理/公式', color: '#10b981' },
  concept_framework: { label: '思维框架', color: '#2dd4bf' },
  method_summary: { label: '方法总结', color: '#f59e0b' },
  method_note: { label: '方法点拨', color: '#fbbf24' },
  pitfall_warning: { label: '易错警示', color: '#f87171' },
  chapter_intro: { label: '章导语', color: '#60a5fa' },
  section_header: { label: '节标题', color: '#94a3b8' },
  noise: { label: '噪点', color: '#64748b' },
}

export const QUICK_CHUNK_TYPES: LogicalChunkType[] = [
  'worked_example',
  'inline_demo',
  'concept_explain',
  'concept_theorem',
  'concept_framework',
  'method_summary',
  'pitfall_warning',
  'variant_problem',
  'exercise',
  'noise',
]

export const ALL_CHUNK_TYPES: LogicalChunkType[] = [
  'worked_example',
  'inline_demo',
  'variant_problem',
  'exercise',
  'concept_explain',
  'concept_theorem',
  'concept_framework',
  'method_summary',
  'method_note',
  'pitfall_warning',
  'chapter_intro',
  'section_header',
  'noise',
]

export function bboxToNorm(bbox: number[] | undefined | null): NormBox {
  if (!bbox || bbox.length !== 4) return { x: 0, y: 0, w: 0.1, h: 0.05 }
  const x0 = Math.max(0, Math.min(1, Number(bbox[0]) || 0))
  const y0 = Math.max(0, Math.min(1, Number(bbox[1]) || 0))
  const x1 = Math.max(x0 + 0.002, Math.min(1, Number(bbox[2]) || x0 + 0.01))
  const y1 = Math.max(y0 + 0.002, Math.min(1, Number(bbox[3]) || y0 + 0.01))
  return {
    x: +x0.toFixed(5),
    y: +y0.toFixed(5),
    w: +(x1 - x0).toFixed(5),
    h: +(y1 - y0).toFixed(5),
  }
}

export function normToBbox(box: NormBox): [number, number, number, number] {
  const x0 = Math.max(0, Math.min(1, box.x))
  const y0 = Math.max(0, Math.min(1, box.y))
  const x1 = Math.max(x0 + 0.002, Math.min(1, box.x + box.w))
  const y1 = Math.max(y0 + 0.002, Math.min(1, box.y + box.h))
  return [+x0.toFixed(5), +y0.toFixed(5), +x1.toFixed(5), +y1.toFixed(5)]
}

export function intersectRatio(marquee: NormBox, box: NormBox): number {
  const ix1 = Math.max(marquee.x, box.x)
  const iy1 = Math.max(marquee.y, box.y)
  const ix2 = Math.min(marquee.x + marquee.w, box.x + box.w)
  const iy2 = Math.min(marquee.y + marquee.h, box.y + box.h)
  if (ix2 <= ix1 || iy2 <= iy1) return 0
  const inter = (ix2 - ix1) * (iy2 - iy1)
  const area = Math.max(box.w * box.h, 1e-6)
  return inter / area
}

function rectsOverlap(a: RectBox, b: RectBox, pad = 6): boolean {
  return !(
    a.left + a.width + pad <= b.left ||
    b.left + b.width + pad <= a.left ||
    a.top + a.height + pad <= b.top ||
    b.top + b.height + pad <= a.top
  )
}

/**
 * MarginNote-style collision-aware floating toolbar placement inside containerRect
 * (adapted from math-teaching-hub/prototype/src/utils/bookBoxKey.ts).
 */
export function computeFloatingBarPosition(
  anchor: RectBox,
  avoidRects: RectBox[],
  containerWidth: number,
  containerHeight: number,
  barWidth: number,
  barHeight: number,
): FloatingBarCoords {
  const pad = 10
  const gap = 10
  const maxLeft = Math.max(pad, containerWidth - barWidth - pad)
  const maxTop = Math.max(pad, containerHeight - barHeight - pad)
  const clampLeft = (v: number) => Math.round(Math.max(pad, Math.min(maxLeft, v)))
  const clampTop = (v: number) => Math.round(Math.max(pad, Math.min(maxTop, v)))

  const centeredX = clampLeft(anchor.left + anchor.width / 2 - barWidth / 2)
  const centeredY = clampTop(anchor.top + anchor.height / 2 - barHeight / 2)

  const candidates: Array<{ placement: FloatingBarCoords['placement']; left: number; top: number }> = [
    { placement: 'above', left: centeredX, top: anchor.top - barHeight - gap },
    { placement: 'below', left: centeredX, top: anchor.top + anchor.height + gap },
    { placement: 'right', left: anchor.left + anchor.width + gap, top: centeredY },
    { placement: 'left', left: anchor.left - barWidth - gap, top: centeredY },
  ]

  for (const cand of candidates) {
    if (cand.left < pad || cand.top < pad || cand.left > maxLeft || cand.top > maxTop) {
      continue
    }
    const rect: RectBox = { left: cand.left, top: cand.top, width: barWidth, height: barHeight }
    if (!avoidRects.some((avoid) => rectsOverlap(rect, avoid, 4))) {
      return { left: Math.round(cand.left), top: Math.round(cand.top), placement: cand.placement }
    }
  }

  return {
    left: clampLeft((containerWidth - barWidth) / 2),
    top: 10,
    placement: 'pinned',
  }
}
