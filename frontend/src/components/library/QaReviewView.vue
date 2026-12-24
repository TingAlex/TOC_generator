<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useQaReview } from '../../composables/useQaReview'
import { useWorkbench } from '../../composables/workbench'
import { libraryApi } from '../../lib/libraryApi'
import type { QaReviewFilter, QaReviewStatus } from '../../lib/libraryTypes'

const app = useWorkbench()
const qa = useQaReview()

const qImgMode = ref<'crop' | 'page'>('crop')
const aImgMode = ref<'crop' | 'page'>('crop')
const hideAnswerBooks = ref(true)
const zoomTitle = ref('')
const zoomUrl = ref('')

const statusFilters: { key: QaReviewFilter; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'pending', label: '待审' },
  { key: 'suspect', label: '疑似' },
  { key: 'unmatched', label: '未匹配' },
  { key: 'matched', label: '已匹配' },
  { key: 'confirmed', label: '已确认' },
  { key: 'rejected', label: '已驳回' },
  { key: 'manual', label: '人工' },
]

const statusLabels: Record<QaReviewStatus, string> = {
  auto_ok: '自动通过',
  suspect: '疑似待审',
  unmatched: '未匹配',
  confirmed: '已确认',
  rejected: '已驳回',
  manual: '人工改绑',
}

const methodLabels: Record<string, string> = {
  inline: '同块内联',
  inline_section: '同块解析',
  trailing_block: '同块末尾',
  trailing_block_collision: '末尾冲突',
  companion_book: '配套答案书',
  companion_book_global: '答案书全局',
  companion_book_collision: '答案书冲突',
  same_chapter_label: '同章匹配',
  exact_label: '精确题号',
  manual_override: '人工绑定',
}

function formatMethod(m: string | undefined): string {
  if (!m) return ''
  return methodLabels[m] || m
}

const summary = computed(() => qa.bookData?.summary ?? null)

const overviewRows = computed(() => {
  const rows = qa.overview?.books ?? []
  const filtered = hideAnswerBooks.value ? rows.filter((b) => !b.is_answer_book) : rows
  return [...filtered].sort((a, b) => {
    const pa = a.suspect + a.unmatched
    const pb = b.suspect + b.unmatched
    if (pb !== pa) return pb - pa
    return b.questions - a.questions
  })
})

const qImageUrl = computed(() => {
  const cur = qa.activeItem
  if (!cur) return ''
  if (qImgMode.value === 'crop' && cur.regions?.length) {
    return libraryApi.unitImageUrl(cur.unit_id, 180)
  }
  return libraryApi.blockPageUrl(cur.book_key, cur.block_id, cur.start_page || 1, 180)
})

const aImageUrl = computed(() => {
  const ans = qa.activeItem?.matched_answer
  if (!ans) return ''
  if (aImgMode.value === 'crop' && ans.ans_unit_id && ans.ans_regions?.length) {
    return libraryApi.unitImageUrl(ans.ans_unit_id, 180)
  }
  return libraryApi.blockPageUrl(ans.ans_book_key, ans.ans_block_id, ans.ans_page || 1, 180)
})

const previewCandUrl = computed(() => {
  if (!qa.previewCandId) return ''
  return libraryApi.unitImageUrl(qa.previewCandId, 160)
})

watch(
  () => qa.activeUnitId,
  () => {
    qImgMode.value = 'crop'
    aImgMode.value = 'crop'
  },
)

function setStatusFilter(next: QaReviewFilter) {
  qa.statusFilter = next
  void qa.loadBook(qa.bookKey, false)
}

function onBlockChange() {
  void qa.loadBook(qa.bookKey, false)
}

function onSearchSubmit() {
  void qa.loadBook(qa.bookKey, false)
}

function jumpToBook(bookKey: string) {
  qa.showOverview = false
  if (app.books.list.some((b) => b.book === bookKey)) {
    void app.choose(bookKey)
  } else {
    void qa.loadBook(bookKey, false)
  }
}

function openZoom(title: string, url: string) {
  if (!url) return
  zoomTitle.value = title
  zoomUrl.value = url.replace(/dpi=\d+/, 'dpi=240')
}

function onKeyEsc(e: KeyboardEvent) {
  if (e.key === 'Escape' && zoomUrl.value) {
    e.preventDefault()
    zoomUrl.value = ''
  }
}

onMounted(() => window.addEventListener('keydown', onKeyEsc))
onUnmounted(() => window.removeEventListener('keydown', onKeyEsc))
</script>
<template>
  <div id="qaReviewView">
    <div id="qaReviewToolbar">
      <div class="qa-toolbar-top">
        <div class="qa-toolbar-left">
          <button
            id="qaOverviewToggle"
            type="button"
            class="mini-btn"
            :class="{ active: qa.showOverview }"
            @click="qa.showOverview = !qa.showOverview"
          >
            📊 全书总览 ({{ qa.overview?.totals.books ?? 0 }}本)
          </button>
          <button
            id="qaRematchBtn"
            type="button"
            class="mini-btn"
            :disabled="!qa.bookKey || qa.rematching || qa.loading"
            title="按最新边界遮罩重新解析并匹配本书（已人工确认/改绑的审核记录会被完整保留）"
            @click="qa.rematchCurrentBook()"
          >
            {{ qa.rematching ? '重跑中…' : '🔄 按最新遮罩重跑本书' }}
          </button>
          <span v-if="qa.bookData" class="qa-family-pill" :title="qa.bookData.book_key">
            配置族：{{ qa.bookData.family }}
          </span>
        </div>

        <div v-if="summary" class="qa-summary-pills">
          <button type="button" class="qa-stat-pill" @click="setStatusFilter('all')">
            总题 <strong>{{ summary.questions }}</strong>
          </button>
          <button type="button" class="qa-stat-pill ok" @click="setStatusFilter('matched')">
            已配 <strong>{{ summary.matched }}</strong>
          </button>
          <button type="button" class="qa-stat-pill warn" @click="setStatusFilter('suspect')">
            疑似 <strong>{{ summary.suspect }}</strong>
          </button>
          <button type="button" class="qa-stat-pill err" @click="setStatusFilter('unmatched')">
            未配 <strong>{{ summary.unmatched }}</strong>
          </button>
          <button type="button" class="qa-stat-pill done" @click="setStatusFilter('confirmed')">
            已确认 <strong>{{ summary.confirmed }}</strong>
          </button>
          <button type="button" class="qa-stat-pill manual" @click="setStatusFilter('manual')">
            人工 <strong>{{ summary.manual }}</strong>
          </button>
          <button type="button" class="qa-stat-pill rej" @click="setStatusFilter('rejected')">
            驳回 <strong>{{ summary.rejected }}</strong>
          </button>
        </div>
      </div>

      <div v-if="!qa.showOverview" class="qa-filter-bar">
        <div class="qa-filter-tabs">
          <button
            v-for="f in statusFilters"
            :key="f.key"
            type="button"
            class="chip-btn"
            :class="{ active: qa.statusFilter === f.key }"
            @click="setStatusFilter(f.key)"
          >
            {{ f.label }}
          </button>
        </div>
        <select
          v-model="qa.blockFilter"
          class="qa-block-select"
          aria-label="按章节块筛选"
          @change="onBlockChange"
        >
          <option value="">全部章节块 ({{ qa.bookData?.blocks.length ?? 0 }})</option>
          <option v-for="b in qa.bookData?.blocks ?? []" :key="b.block_id" :value="b.block_id">
            [{{ b.block_id }}] {{ b.title }} ({{ b.q_count }}题)
          </option>
        </select>
        <form class="qa-search-form" @submit.prevent="onSearchSubmit">
          <input
            v-model="qa.query"
            placeholder="筛题号或题干关键词…"
            aria-label="筛选题目"
          />
          <button type="submit" class="mini-btn" :disabled="qa.loading">筛选</button>
        </form>
      </div>
    </div>

    <div v-if="qa.showOverview" id="qaOverviewPane" class="lib-scroll">
      <div class="qa-overview-head">
        <div>
          <strong>全库题答匹配总览</strong>
          <span v-if="qa.overview" class="inspector-sub">
            · 共 {{ qa.overview.totals.questions }} 题 / 已匹配 {{ qa.overview.totals.matched }} 题 /
            疑似 {{ qa.overview.totals.suspect }} / 未匹配 {{ qa.overview.totals.unmatched }} /
            已确认 {{ qa.overview.totals.confirmed }}
          </span>
        </div>
        <label class="qa-checkbox">
          <input v-model="hideAnswerBooks" type="checkbox" />
          仅显示主书/讲解书（隐藏纯答案册）
        </label>
      </div>
      <table class="qa-overview-table">
        <thead>
          <tr>
            <th>书目</th>
            <th>配置族</th>
            <th>总题数</th>
            <th>已匹配</th>
            <th>匹配率</th>
            <th>疑似待审</th>
            <th>未匹配</th>
            <th>已确认</th>
            <th>人工/驳回</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in overviewRows"
            :key="row.book_key"
            :class="{ active: row.book_key === qa.bookKey }"
            @click="jumpToBook(row.book_key)"
          >
            <td class="qa-ov-book" :title="row.book_key">{{ row.book_title }}</td>
            <td><span class="tag">{{ row.family }}</span></td>
            <td>{{ row.questions }}</td>
            <td>{{ row.matched }}</td>
            <td>
              {{ row.questions ? Math.round((row.matched / row.questions) * 100) + '%' : '—' }}
            </td>
            <td :class="{ 'qa-num-warn': row.suspect > 0 }">{{ row.suspect }}</td>
            <td :class="{ 'qa-num-err': row.unmatched > 0 }">{{ row.unmatched }}</td>
            <td class="qa-num-ok">{{ row.confirmed }}</td>
            <td>{{ row.manual }} / {{ row.rejected }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-else id="qaReviewSplit">
      <div id="qaListPane">
        <div class="qa-list-head">
          <span>
            命中 {{ qa.bookData?.total ?? 0 }} 题
            <template v-if="qa.items.length < (qa.bookData?.total ?? 0)">
              （显示前 {{ qa.items.length }} 条）
            </template>
          </span>
          <span v-if="qa.loading" class="inspector-sub">加载中…</span>
        </div>

        <div v-if="qa.error" class="lib-error-box">{{ qa.error }}</div>
        <div v-else-if="!qa.loading && !qa.items.length" class="lib-empty-hint">
          当前筛选条件下没有题目。可切换上方状态筛选或点击「全书总览」选择其他书目。
        </div>

        <div v-else class="qa-list-scroll">
          <div
            v-for="it in qa.items"
            :key="it.unit_id"
            class="qa-item-row"
            :class="{ active: qa.activeItem?.unit_id === it.unit_id }"
            @click="qa.selectUnit(it)"
          >
            <div class="qa-item-top">
              <strong class="qa-item-label">{{ it.label }}</strong>
              <span class="qa-status-badge" :class="'st-' + it.review_status">
                {{ statusLabels[it.review_status] }}
              </span>
              <span v-if="it.matched_answer" class="qa-conf-pill">
                {{ Math.round(it.matched_answer.match_confidence * 100) }}%
              </span>
              <span class="qa-item-page">p{{ it.start_page }}</span>
            </div>
            <div class="qa-item-meta">
              <span class="qa-item-block" :title="it.block_title">[{{ it.block_id }}] {{ it.block_title }}</span>
              <span v-if="it.matched_answer" class="tag">
                {{ formatMethod(it.matched_answer.match_method) }}
              </span>
            </div>
            <div v-if="it.anomalies.length" class="qa-item-anomalies">
              <span v-for="a in it.anomalies" :key="a" class="badge-warn">{{ a }}</span>
            </div>
            <div class="qa-item-snippet">{{ it.plain_text.slice(0, 80) }}</div>
          </div>
        </div>
      </div>

      <div id="qaDetailPane">
        <div v-if="!qa.activeItem" class="lib-empty-hint">
          在左侧选择一道题，即可对照「题目裁剪原图」与「答案裁剪原图」进行核验、标错或人工改绑。
        </div>

        <template v-else>
          <div class="qa-action-bar">
            <div class="qa-nav-group">
              <button type="button" class="mini-btn" :disabled="qa.activeIndex <= 0" @click="qa.step(-1)">
                ◀ 上一题 [K]
              </button>
              <span class="qa-pos-label">{{ qa.activeIndex + 1 }} / {{ qa.items.length }}</span>
              <button
                type="button"
                class="mini-btn"
                :disabled="qa.activeIndex >= qa.items.length - 1"
                @click="qa.step(1)"
              >
                下一题 ▶ [J]
              </button>
              <button type="button" class="mini-btn" @click="qa.nextPending()">下一待审 [N]</button>
            </div>

            <div class="qa-review-btns">
              <button
                type="button"
                class="mini-btn qa-btn-confirm"
                :disabled="qa.saving"
                @click="qa.applyReview('confirmed', undefined, true)"
              >
                ✓ 确认匹配 [C]
              </button>
              <button
                type="button"
                class="mini-btn qa-btn-reject"
                :disabled="qa.saving"
                @click="qa.applyReview('rejected', undefined, false)"
              >
                ✕ 标错解绑 [X]
              </button>
              <button
                type="button"
                class="mini-btn"
                :class="{ active: qa.linking }"
                :disabled="qa.saving"
                @click="qa.linking ? (qa.linking = false) : qa.openRelink()"
              >
                🔗 改绑答案 [L]
              </button>
              <button
                v-if="['confirmed', 'rejected', 'manual'].includes(qa.activeItem.review_status)"
                type="button"
                class="mini-btn"
                :disabled="qa.saving"
                @click="qa.applyReview('reset', undefined, false)"
              >
                ↺ 还原自动
              </button>
            </div>

            <input
              v-model="qa.noteDraft"
              class="qa-note-input"
              placeholder="可选：审核备注（点确认/标错/改绑时一并保存）"
              aria-label="审核备注"
            />
          </div>

          <div v-if="qa.linking" class="qa-candidate-panel">
            <div class="qa-cand-head">
              <strong>选择候选答案进行改绑</strong>
              <form class="qa-cand-search" @submit.prevent="qa.searchCandidates()">
                <input
                  v-model="qa.candQuery"
                  placeholder="输入题号或答案关键词，回车搜索…"
                  aria-label="搜索候选答案"
                />
                <button type="submit" class="mini-btn" :disabled="qa.candLoading">
                  {{ qa.candLoading ? '搜索中…' : '搜候选' }}
                </button>
                <button type="button" class="mini-btn" @click="qa.linking = false">关闭 [Esc]</button>
              </form>
            </div>
            <div class="qa-cand-body">
              <div class="qa-cand-list">
                <div v-if="!qa.candidates.length && !qa.candLoading" class="lib-empty-hint">
                  未找到候选答案，可输入关键词搜索全书答案。
                </div>
                <div
                  v-for="cand in qa.candidates"
                  :key="cand.unit_id"
                  class="qa-cand-row"
                  :class="{ active: qa.previewCandId === cand.unit_id }"
                  @click="qa.previewCandId = cand.unit_id"
                >
                  <div class="qa-cand-row-main">
                    <div class="qa-item-top">
                      <strong>{{ cand.label }}</strong>
                      <span class="tag">{{ cand.book_title }}</span>
                      <span class="qa-item-page">p{{ cand.start_page }}</span>
                    </div>
                    <div class="qa-item-meta">[{{ cand.block_id }}] {{ cand.block_title }}</div>
                    <div class="qa-item-snippet">{{ cand.plain_text.slice(0, 90) }}</div>
                  </div>
                  <button
                    type="button"
                    class="mini-btn qa-btn-confirm"
                    :disabled="qa.saving"
                    @click.stop="qa.applyReview('manual', cand.unit_id, false)"
                  >
                    绑定此答案
                  </button>
                </div>
              </div>
              <div class="qa-cand-preview">
                <div v-if="previewCandUrl" class="qa-img-box">
                  <img
                    :src="previewCandUrl"
                    alt="候选答案预览"
                    @click="openZoom('候选答案预览', previewCandUrl)"
                  />
                </div>
                <div v-else class="lib-empty-hint">点击左侧候选答案可在此预览原图</div>
              </div>
            </div>
          </div>

          <div class="qa-img-compare">
            <section class="qa-pane-card">
              <div class="qa-pane-head">
                <div class="qa-pane-title">
                  <span class="badge-qa">题目</span>
                  <strong>{{ qa.activeItem.label }}</strong>
                  <span class="qa-status-badge" :class="'st-' + qa.activeItem.review_status">
                    {{ statusLabels[qa.activeItem.review_status] }}
                  </span>
                </div>
                <div class="qa-pane-tools">
                  <button
                    type="button"
                    class="mini-btn"
                    :class="{ active: qImgMode === 'crop' }"
                    :disabled="!qa.activeItem.regions?.length"
                    @click="qImgMode = 'crop'"
                  >
                    裁剪图
                  </button>
                  <button
                    type="button"
                    class="mini-btn"
                    :class="{ active: qImgMode === 'page' }"
                    @click="qImgMode = 'page'"
                  >
                    整页原图
                  </button>
                  <button
                    type="button"
                    class="mini-btn"
                    @click="openZoom('题目 ' + qa.activeItem.label, qImageUrl)"
                  >
                    🔍 放大
                  </button>
                </div>
              </div>
              <div class="qa-pane-sub">
                [{{ qa.activeItem.block_id }}] {{ qa.activeItem.block_title }} · 块内第 {{ qa.activeItem.start_page }} 页
                <template v-if="qa.activeItem.pdf_page">（PDF p{{ qa.activeItem.pdf_page }}）</template>
                <template v-if="qa.activeItem.meta?.year"> · {{ qa.activeItem.meta.year }}</template>
                <template v-if="qa.activeItem.meta?.exam_source"> · {{ qa.activeItem.meta.exam_source }}</template>
              </div>
              <div class="qa-img-box">
                <img
                  v-if="qImageUrl"
                  :key="qImageUrl"
                  :src="qImageUrl"
                  :alt="'题目 ' + qa.activeItem.label"
                  @click="openZoom('题目 ' + qa.activeItem.label, qImageUrl)"
                />
              </div>
              <details class="qa-ocr-details">
                <summary>展开题目 OCR 文本与元信息</summary>
                <pre class="ocr-text">{{ qa.activeItem.plain_text }}</pre>
              </details>
            </section>

            <section class="qa-pane-card">
              <div class="qa-pane-head">
                <div class="qa-pane-title">
                  <span class="badge-onenote">答案</span>
                  <template v-if="qa.activeItem.matched_answer">
                    <strong>{{ qa.activeItem.matched_answer.ans_book_title }}</strong>
                    <span class="tag">{{ formatMethod(qa.activeItem.matched_answer.match_method) }}</span>
                    <span class="qa-conf-pill">
                      置信度 {{ Math.round(qa.activeItem.matched_answer.match_confidence * 100) }}%
                    </span>
                  </template>
                  <template v-else>
                    <strong class="qa-num-err">暂无绑定答案</strong>
                  </template>
                </div>
                <div v-if="qa.activeItem.matched_answer" class="qa-pane-tools">
                  <button
                    type="button"
                    class="mini-btn"
                    :class="{ active: aImgMode === 'crop' }"
                    :disabled="!qa.activeItem.matched_answer.ans_unit_id || !qa.activeItem.matched_answer.ans_regions?.length"
                    @click="aImgMode = 'crop'"
                  >
                    裁剪图
                  </button>
                  <button
                    type="button"
                    class="mini-btn"
                    :class="{ active: aImgMode === 'page' }"
                    @click="aImgMode = 'page'"
                  >
                    整页原图
                  </button>
                  <button
                    type="button"
                    class="mini-btn"
                    @click="openZoom('答案 ' + qa.activeItem.label, aImageUrl)"
                  >
                    🔍 放大
                  </button>
                </div>
              </div>

              <template v-if="qa.activeItem.matched_answer">
                <div class="qa-pane-sub">
                  [{{ qa.activeItem.matched_answer.ans_block_id }}]
                  {{ qa.activeItem.matched_answer.ans_block_title }} · 块内第
                  {{ qa.activeItem.matched_answer.ans_page }} 页
                </div>
                <div class="qa-img-box">
                  <img
                    v-if="aImageUrl"
                    :key="aImageUrl"
                    :src="aImageUrl"
                    :alt="'答案 ' + qa.activeItem.label"
                    @click="openZoom('答案 ' + qa.activeItem.label, aImageUrl)"
                  />
                </div>
                <details class="qa-ocr-details">
                  <summary>展开答案 OCR 文本</summary>
                  <pre class="ocr-text">{{ qa.activeItem.matched_answer.ans_snippet }}</pre>
                </details>
              </template>

              <div v-else class="qa-empty-ans">
                <p>
                  {{
                    qa.activeItem.review_status === 'rejected'
                      ? '该题已人工标错并解绑，可点击下方按钮为其绑定正确的新答案。'
                      : '当前未自动匹配到答案（可能是原书无对应答案、或题号 OCR 识别偏差）。'
                  }}
                </p>
                <button type="button" class="mini-btn active" @click="qa.openRelink()">
                  🔗 搜索并绑定候选答案 [L]
                </button>
              </div>
            </section>
          </div>
        </template>
      </div>
    </div>

    <footer id="qaReviewFooter">
      <span id="qaStatus" :class="{ warning: qa.warning }">{{ qa.message }}</span>
      <span class="inspector-sub">快捷键：J/K 切题 · N 下一待审 · C 确认 · X 标错 · L 改绑答案</span>
    </footer>

    <Teleport to="body">
      <div v-if="zoomUrl" id="a4PreviewModal" @click.self="zoomUrl = ''">
        <div class="a4-modal-dialog">
          <div class="a4-modal-head">
            <div class="a4-modal-meta"><strong>{{ zoomTitle }}</strong></div>
            <div class="a4-modal-controls">
              <button type="button" class="mini-btn" @click="zoomUrl = ''">关闭 [Esc]</button>
            </div>
          </div>
          <div class="a4-modal-body zoom-width">
            <img :src="zoomUrl" :alt="zoomTitle" />
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>
