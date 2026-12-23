<script setup lang="ts">
import { computed, onUnmounted } from 'vue'
import { useWorkbench } from '../../composables/workbench'
import { ALL_CHUNK_TYPES, CHUNK_TYPE_META } from '../../lib/chunkBoxGeometry'
import type { ChunkLayoutMode, LogicalChunkReviewStatus, LogicalChunkType, LogicalChunkTypeFilter } from '../../lib/libraryTypes'
import ChunkPdfCanvas from './ChunkPdfCanvas.vue'

const app = useWorkbench()
const { chunks: ch } = app

const typeFilters: { key: LogicalChunkTypeFilter; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'examples', label: '例题' },
  { key: 'concepts', label: '讲解' },
  { key: 'methods', label: '方法' },
  { key: 'exercises', label: '习题' },
  { key: 'noise', label: '噪点' },
]

const statusLabels: Record<LogicalChunkReviewStatus, string> = {
  auto: '自动',
  auto_repaired: '已补',
  needs_review: '待复核',
  confirmed: '✓',
  edited: '✎',
}

const layoutModes: { key: ChunkLayoutMode; label: string }[] = [
  { key: 'single', label: '单栏排版' },
  { key: 'main_plus_margin', label: '主栏 + 侧栏批注' },
  { key: 'two_col', label: '双栏排版' },
]

const summary = computed(() => ch.bookData?.summary ?? null)

function setTypeFilter(t: LogicalChunkTypeFilter) {
  ch.typeFilter = t
  ch.statusFilter = 'all'
  if (t === 'noise') ch.hideNoise = false
}

function setStatusFilter(s: 'all' | 'pending' | LogicalChunkReviewStatus) {
  ch.statusFilter = s
  if (s !== 'all') ch.typeFilter = 'all'
}

function onBlockChange(e: Event) {
  const val = (e.target as HTMLSelectElement).value
  if (val) void ch.loadScene(ch.bookKey, val, false)
}

function onActiveTypeChange(e: Event) {
  if (!ch.activeChunk) return
  const val = (e.target as HTMLSelectElement).value as LogicalChunkType
  void ch.updateChunk(ch.activeChunk.chunk_id, { chunk_type: val, review_status: 'edited' }, false)
}

function jumpToBook(bookKey: string) {
  ch.showOverview = false
  if (app.books.list.some((b) => b.book === bookKey)) {
    void app.choose(bookKey)
  } else {
    void ch.loadBook(bookKey, false)
  }
}

function toggleDrawNew() {
  ch.selectedAtomIds = []
  ch.drawMode = ch.drawMode === 'new-chunk' ? 'none' : 'new-chunk'
}

function toggleAddRegion() {
  ch.drawMode = ch.drawMode === 'add-region' ? 'none' : 'add-region'
}

onUnmounted(() => ch.stopPolling())
</script>

<template>
  <div id="chunkReviewView">
    <div id="chunkToolbar">
      <div class="qa-toolbar-top">
        <div class="qa-toolbar-left">
          <button
            id="chunkOverviewToggle"
            type="button"
            class="mini-btn"
            :class="{ active: ch.showOverview }"
            @click="ch.showOverview = !ch.showOverview"
          >
            📊 总览 ({{ ch.overview?.totals.chunked_blocks ?? 0 }}/{{ ch.overview?.totals.blocks ?? 0 }})
          </button>
          <button
            id="chunkRuleToggle"
            type="button"
            class="mini-btn"
            :class="{ active: ch.editingRule }"
            :disabled="!ch.bookData"
            @click="ch.editingRule = !ch.editingRule"
          >
            📜 规则卡
          </button>
          <button
            id="chunkRerunBlockBtn"
            type="button"
            class="mini-btn"
            :disabled="!ch.blockId || ch.job?.running"
            title="用 gpt-6-luna 和当前规则卡重新切分当前章节"
            @click="ch.runChunking(ch.blockId, true)"
          >
            🔄 重跑本节
          </button>
          <button
            id="chunkRunBookBtn"
            type="button"
            class="mini-btn"
            :disabled="!ch.bookKey || ch.job?.running"
            title="后台运行本书尚未切分的章节块"
            @click="ch.runChunking('', false)"
          >
            ⚡ 跑未切块
          </button>
          <span v-if="ch.job?.running" class="chunk-job-pill">
            切块中 {{ ch.job.done_blocks }}/{{ ch.job.total_blocks || '?' }} ({{ ch.job.current_block || '…' }})
          </span>
        </div>

        <div class="chunk-mode-tools">
          <button
            type="button"
            class="mini-btn"
            :class="{ active: ch.mode === 'box' }"
            @click="ch.mode = 'box'"
          >
            🖱️ 框选微调
          </button>
          <button
            type="button"
            class="mini-btn"
            :class="{ active: ch.mode === 'browse' }"
            @click="ch.mode = 'browse'; ch.drawMode = 'none'"
          >
            👁️ 纯浏览
          </button>
          <button
            type="button"
            class="mini-btn"
            :class="{ active: ch.showAtoms }"
            title="叠加显示底层 OCR 原子框，可拉框组合成新块或并入已有块"
            @click="ch.showAtoms = !ch.showAtoms"
          >
            {{ ch.showAtoms ? '✓ OCR原子' : 'OCR原子' }}
          </button>
          <button
            type="button"
            class="mini-btn"
            :class="{ active: ch.drawMode === 'new-chunk' }"
            :disabled="!ch.blockId"
            title="直接在 PDF 页面上按住拖拽画新逻辑组块"
            @click="ch.mode = 'box'; toggleDrawNew()"
          >
            ✏️ 画新框
          </button>
          <button
            type="button"
            class="mini-btn"
            :class="{ active: !ch.hideNoise }"
            @click="ch.hideNoise = !ch.hideNoise"
          >
            {{ ch.hideNoise ? '已隐噪点' : '显示噪点' }}
          </button>
        </div>

        <div v-if="summary" class="qa-summary-pills">
          <button type="button" class="qa-stat-pill" @click="setTypeFilter('all')">
            总 <strong>{{ summary.chunks }}</strong>
          </button>
          <button type="button" class="qa-stat-pill ok" @click="setTypeFilter('examples')">
            例 <strong>{{ summary.examples }}</strong>
          </button>
          <button type="button" class="qa-stat-pill manual" @click="setTypeFilter('concepts')">
            讲 <strong>{{ summary.concepts }}</strong>
          </button>
          <button type="button" class="qa-stat-pill err" @click="setStatusFilter('needs_review')">
            待 <strong>{{ summary.needs_review }}</strong>
          </button>
          <button type="button" class="qa-stat-pill done" @click="setStatusFilter('confirmed')">
            ✓ <strong>{{ summary.confirmed }}</strong>
          </button>
        </div>
      </div>

      <div v-if="ch.editingRule && ch.bookData" class="chunk-rule-drawer">
        <div class="chunk-rule-head">
          <strong>{{ ch.bookData.book_title }} · 规则卡（{{ ch.bookData.family }}）</strong>
          <select v-model="ch.ruleModeDraft" class="qa-block-select" aria-label="版面模式">
            <option v-for="m in layoutModes" :key="m.key" :value="m.key">{{ m.label }}</option>
          </select>
          <span v-if="ch.bookData.rule_card.has_override" class="badge-warn">单书已自定义覆盖</span>
          <div class="chunk-rule-actions">
            <button type="button" class="mini-btn" :disabled="ch.savingRule" @click="ch.saveRule(false)">
              💾 保存规则卡
            </button>
            <button
              type="button"
              class="mini-btn active"
              :disabled="ch.savingRule || !ch.blockId || ch.job?.running"
              @click="ch.saveRule(true)"
            >
              💾 保存并重跑本节
            </button>
            <button type="button" class="mini-btn" @click="ch.editingRule = false">收起</button>
          </div>
        </div>
        <textarea v-model="ch.ruleTextDraft" class="chunk-rule-textarea" rows="4" aria-label="规则卡内容" />
      </div>
    </div>

    <!-- Book Overview Table -->
    <div v-if="ch.showOverview" id="chunkOverviewPane" class="lib-scroll">
      <div class="qa-overview-head">
        <div>
          <strong>全库逻辑组块进度总览</strong>
          <span v-if="ch.overview" class="inspector-sub">
            · 已切 {{ ch.overview.totals.chunked_blocks }}/{{ ch.overview.totals.blocks }} 节 /
            共 {{ ch.overview.totals.chunks }} 组块 / 待复核 {{ ch.overview.totals.needs_review }} /
            已确认 {{ ch.overview.totals.confirmed }}
          </span>
        </div>
      </div>
      <table class="qa-overview-table">
        <thead>
          <tr>
            <th>书目</th>
            <th>配置族</th>
            <th>已切章节</th>
            <th>总组块</th>
            <th>例题/示例</th>
            <th>讲解/定理</th>
            <th>方法/易错</th>
            <th>变式/习题</th>
            <th>待复核</th>
            <th>已确认/编辑</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in ch.overview?.books ?? []"
            :key="row.book_key"
            :class="{ active: row.book_key === ch.bookKey }"
            @click="jumpToBook(row.book_key)"
          >
            <td class="qa-ov-book" :title="row.book_key">{{ row.book_title }}</td>
            <td><span class="tag">{{ row.family }}</span></td>
            <td>
              <span :class="{ 'qa-num-ok': row.chunked_blocks === row.blocks && row.blocks > 0 }">
                {{ row.chunked_blocks }} / {{ row.blocks }}
              </span>
            </td>
            <td>{{ row.chunks }}</td>
            <td>{{ row.examples }}</td>
            <td>{{ row.concepts }}</td>
            <td>{{ row.methods }}</td>
            <td>{{ row.exercises }}</td>
            <td :class="{ 'qa-num-err': row.needs_review > 0 }">{{ row.needs_review }}</td>
            <td>{{ row.confirmed }} / {{ row.edited }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- Main 2-column Full-PDF Interactive Workspace -->
    <div v-else id="chunkPdfSplit">
      <div id="chunkOutlinePane">
        <div class="chunk-block-nav">
          <select
            class="qa-block-select chunk-block-select"
            :value="ch.blockId"
            aria-label="选择章节块"
            @change="onBlockChange"
          >
            <option v-for="b in ch.blocks" :key="b.block_id" :value="b.block_id">
              {{ b.chunked ? '✓' : '○' }} [{{ b.block_id }}] {{ b.title }} ({{ b.chunk_count }})
            </option>
          </select>
        </div>

        <div class="chunk-outline-filters">
          <div class="qa-filter-tabs">
            <button
              v-for="f in typeFilters"
              :key="f.key"
              type="button"
              class="chip-btn mini-chip"
              :class="{ active: ch.typeFilter === f.key && ch.statusFilter === 'all' }"
              @click="setTypeFilter(f.key)"
            >
              {{ f.label }}
            </button>
          </div>
          <input
            v-model="ch.query"
            class="chunk-outline-search"
            placeholder="筛本节标题或正文…"
            aria-label="筛选本节组块"
          />
        </div>

        <div class="qa-list-head">
          <span>
            本节 {{ ch.filteredChunks.length }} / {{ ch.allSceneChunks.length }} 块
          </span>
          <button
            v-if="ch.selectedChunkIds.length >= 2"
            type="button"
            class="mini-btn active"
            @click="ch.mergeSelectedChunks()"
          >
            合并已选({{ ch.selectedChunkIds.length }})
          </button>
        </div>

        <div v-if="ch.error" class="lib-error-box">{{ ch.error }}</div>
        <div v-else-if="!ch.sceneLoading && !ch.filteredChunks.length" class="lib-empty-hint">
          本节暂无逻辑组块，可点击上方「🔄 重跑本节」或直接「✏️ 画新框」。
        </div>

        <div v-else class="qa-list-scroll">
          <div
            v-for="it in ch.filteredChunks"
            :key="it.chunk_id"
            class="chunk-item-row"
            :class="{
              active: ch.selectedChunkIds.includes(it.chunk_id),
              noise: it.chunk_type === 'noise',
            }"
            @mouseenter="ch.hoveredChunkId = it.chunk_id"
            @mouseleave="ch.hoveredChunkId = null"
            @click="ch.jumpToChunk(it)"
          >
            <div class="qa-item-top">
              <span class="chunk-type-pill" :style="{ '--ctype': CHUNK_TYPE_META[it.chunk_type]?.color || '#64748b' }">
                {{ CHUNK_TYPE_META[it.chunk_type]?.label || it.chunk_type }}
              </span>
              <strong class="qa-item-label">{{ it.label || it.title || '未命名' }}</strong>
              <span class="qa-item-page">p{{ it.start_page }}{{ it.end_page !== it.start_page ? '-' + it.end_page : '' }}</span>
            </div>
            <div v-if="it.title && it.label" class="chunk-item-title">{{ it.title }}</div>
            <div class="qa-item-meta">
              <span class="tag">{{ it.regions.length }} 框 · {{ it.atom_ids.length }} 原子</span>
              <span class="chunk-status-dot" :class="'cst-' + it.review_status">
                {{ statusLabels[it.review_status] }}
              </span>
            </div>
          </div>
        </div>

        <!-- Compact Inspector for Active Chunk -->
        <div v-if="ch.activeChunk" class="chunk-side-editor">
          <div class="chunk-side-head">
            <select
              class="qa-block-select"
              :value="ch.activeChunk.chunk_type"
              aria-label="修改当前块类型"
              @change="onActiveTypeChange"
            >
              <option v-for="t in ALL_CHUNK_TYPES" :key="t" :value="t">
                {{ CHUNK_TYPE_META[t].label }}
              </option>
            </select>
            <button
              type="button"
              class="mini-btn qa-btn-confirm"
              :disabled="ch.saving"
              @click="ch.updateChunk(ch.activeChunk.chunk_id, { review_status: 'confirmed', review_note: ch.noteDraft }, true)"
            >
              ✓ 确认
            </button>
          </div>
          <div class="chunk-side-row">
            <input v-model="ch.labelDraft" placeholder="标签" aria-label="标签" />
            <input v-model="ch.titleDraft" placeholder="标题" aria-label="标题" />
          </div>
          <div class="chunk-side-row">
            <input v-model="ch.noteDraft" placeholder="备注…" aria-label="备注" />
            <button
              type="button"
              class="mini-btn"
              :disabled="ch.saving"
              @click="ch.updateChunk(ch.activeChunk.chunk_id, { label: ch.labelDraft, title: ch.titleDraft, review_note: ch.noteDraft, review_status: 'edited' }, false)"
            >
              保存
            </button>
          </div>
          <div class="chunk-side-actions">
            <button type="button" class="mini-btn" @click="ch.showOcrText = !ch.showOcrText">
              {{ ch.showOcrText ? '收起 OCR' : '查看 OCR' }}
            </button>
            <button
              type="button"
              class="mini-btn qa-btn-reject"
              @click="ch.deleteChunk(ch.activeChunk.chunk_id)"
            >
              删整块
            </button>
          </div>
          <pre v-if="ch.showOcrText" class="chunk-ocr-mini">{{ ch.activeChunk.plain_text || '（手绘区域暂无 OCR 文本）' }}</pre>
        </div>
      </div>

      <div id="chunkCanvasPane">
        <ChunkPdfCanvas
          v-if="ch.scene"
          :book-key="ch.scene.book_key"
          :block-id="ch.scene.block_id"
          :page-count="ch.scene.page_count"
          :chunks="ch.allSceneChunks"
          :atoms="ch.scene.atoms"
          :current-page="ch.currentPage"
          :per-screen="ch.perScreen"
          :step="ch.step"
          :zoom="ch.zoom"
          :fit-width="ch.fitWidth"
          :mode="ch.mode"
          :show-atoms="ch.showAtoms"
          :hide-noise="ch.hideNoise"
          :draw-mode="ch.drawMode"
          :selected-chunk-ids="ch.selectedChunkIds"
          :active-region-idx="ch.activeRegionIdx"
          :selected-atom-ids="ch.selectedAtomIds"
          :hovered-chunk-id="ch.hoveredChunkId"
          :flash-chunk-id="ch.flashChunkId"
          :can-prev-block="ch.canPrevBlock"
          :can-next-block="ch.canNextBlock"
          @update:page="(p) => (ch.currentPage = p)"
          @update:per-screen="(n) => (ch.perScreen = n)"
          @update:step="(s) => (ch.step = s)"
          @update:zoom="(z) => (ch.zoom = z)"
          @update:fit-width="(v) => (ch.fitWidth = v)"
          @prev-block="ch.stepBlock(-1)"
          @next-block="ch.stepBlock(1)"
          @select-chunk-piece="ch.selectChunkPiece"
          @hover-chunk="(id) => (ch.hoveredChunkId = id)"
          @toggle-atom="ch.toggleAtom"
          @marquee-atoms="ch.marqueeAtoms"
          @marquee-chunks="ch.marqueeChunks"
          @manual-draw="ch.manualDraw"
          @commit-region-resize="ch.resizeRegion"
          @clear-selection="ch.clearSelection"
          @clear-atoms="ch.selectedAtomIds = []"
          @create-from-atoms="ch.createFromAtoms"
          @append-to-chunk="ch.appendSelectedAtomsToActive"
          @update-chunk-type="(cid, t) => ch.updateChunk(cid, { chunk_type: t, review_status: 'edited' }, false)"
          @confirm-chunk="(cid) => ch.updateChunk(cid, { review_status: 'confirmed', review_note: ch.noteDraft }, false)"
          @toggle-add-region="toggleAddRegion"
          @delete-region="ch.deleteRegion"
          @delete-chunk="ch.deleteChunk"
          @merge-selected="ch.mergeSelectedChunks"
        />
        <div v-else class="lib-empty-hint" style="margin: auto">
          {{ ch.sceneLoading ? '正在加载教辅 PDF 页面与逻辑组块…' : '请在左侧选择一本书和章节块开始审校' }}
        </div>
      </div>
    </div>

    <footer id="chunkReviewFooter">
      <span id="chunkStatus" :class="{ warning: ch.warning }">{{ ch.message }}</span>
      <span class="inspector-sub">点框拖手柄微调 · Shift+点击多选合并 · 框选 OCR 原子组新块 · Ctrl+滚轮缩放</span>
    </footer>
  </div>
</template>
