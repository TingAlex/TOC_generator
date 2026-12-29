<script setup lang="ts">
import { computed, ref } from 'vue'
import { useWorkbench } from '../../composables/workbench'
import { api } from '../../lib/api'
import type { PageItem } from '../../lib/types'

const app = useWorkbench()
const pages = computed(() => app.mask.unsplitPages)
const cols = ref<3 | 4 | 5>(3)
const topFrac = ref<1 | 0.5>(1)
const selected = ref<number[]>([])
const busy = ref(false)
const error = ref('')

const selectedSet = computed(() => new Set(selected.value))

function thumbUrl(p: PageItem) {
  return api.pageThumbUrl(app.books.active, p.pdf_page, topFrac.value, 96)
}

function toggle(pdfPage: number) {
  if (busy.value) return
  if (selectedSet.value.has(pdfPage)) {
    selected.value = selected.value.filter((x) => x !== pdfPage)
  } else {
    selected.value = [...selected.value, pdfPage].sort((a, b) => a - b)
  }
}

function selectAll() {
  selected.value = pages.value.map((p) => p.pdf_page)
}

function clearSelection() {
  selected.value = []
}

function jumpToEdit(pdfPage: number) {
  if (busy.value) return
  app.scanOpen = false
  app.mask.selectUnsplit(pdfPage)
}

async function promoteSelected() {
  if (busy.value || !selected.value.length) return
  busy.value = true
  error.value = ''
  try {
    await app.mask.promoteStarts(selected.value)
    app.scanOpen = false
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    busy.value = false
  }
}

function close() {
  if (busy.value) return
  app.scanOpen = false
}
</script>

<template>
  <div id="scanStartsModal" role="dialog" aria-label="漏拆快扫 · 未拆分章节起点" @click.self="close">
    <div class="modal scan-modal">
      <div class="modal-bar">
        <strong>漏拆快扫 · 未拆分章节起点（{{ pages.length }} 页）</strong>
        <div class="scan-controls">
          <button type="button" :class="{ active: topFrac === 1 }" @click="topFrac = 1">整页</button>
          <button type="button" :class="{ active: topFrac === 0.5 }" @click="topFrac = 0.5">顶部 50%</button>
          <button type="button" :class="{ active: cols === 3 }" @click="cols = 3">3 列</button>
          <button type="button" :class="{ active: cols === 4 }" @click="cols = 4">4 列</button>
          <button type="button" :class="{ active: cols === 5 }" @click="cols = 5">5 列</button>
          <button type="button" :disabled="!pages.length || busy" @click="selectAll">全选</button>
          <button type="button" :disabled="!selected.length || busy" @click="clearSelection">清空</button>
        </div>
        <button id="closeScanModal" type="button" :disabled="busy" @click="close">关闭 Esc</button>
      </div>

      <div class="scan-tip">
        完整预览所有未拆分章节起始页（默认整页显示）：无论新标题在页顶、中部还是靠下位置，只要含上一节残文即可点击卡片勾选后批量加入待审，或点「去切分 →」直接编辑。
      </div>

      <div v-if="error" class="sync-error" role="alert">{{ error }}</div>

      <div v-if="!pages.length" class="sync-empty">
        本书所有章节起始页都已在遮罩审核列表中，没有遗漏的未拆分起点。
      </div>

      <div v-else class="scan-grid" :style="{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }">
        <div
          v-for="p in pages"
          :key="p.pdf_page"
          class="scan-card"
          :class="{ selected: selectedSet.has(p.pdf_page) }"
          :data-scan-page="p.pdf_page"
        >
          <div class="scan-card-head">
            <label class="scan-check">
              <input
                type="checkbox"
                :checked="selectedSet.has(p.pdf_page)"
                :disabled="busy"
                @change="toggle(p.pdf_page)"
              />
              <strong>p{{ p.pdf_page }}</strong>
              <span class="scan-pr">印刷 p{{ p.printed_page }}</span>
            </label>
            <button
              type="button"
              class="scan-jump"
              :disabled="busy"
              title="直接打开该页画布拉切线"
              @click.stop="jumpToEdit(p.pdf_page)"
            >
              去切分 →
            </button>
          </div>
          <div class="scan-card-title" :title="p.sections.join(' → ')">
            {{ p.sections[0] }} → {{ p.sections[1] }}
          </div>
          <div class="scan-thumb-wrap" @click="toggle(p.pdf_page)">
            <img :src="thumbUrl(p)" :alt="'PDF p' + p.pdf_page" loading="lazy" decoding="async" />
          </div>
        </div>
      </div>

      <div class="sync-footer">
        <span class="sync-hint">
          已勾选 <strong>{{ selected.length }}</strong> / {{ pages.length }} 页（加入待审后将自动跳转至首张补录页）
        </span>
        <button
          id="promoteStartsBtn"
          type="button"
          class="sync-primary"
          :disabled="busy || !selected.length"
          @click="promoteSelected"
        >
          {{ busy ? '正在加入待审队列…' : `加入遮罩待审队列（${selected.length} 页）` }}
        </button>
      </div>
    </div>
  </div>
</template>
