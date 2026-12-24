import { computed, reactive, ref } from 'vue'
import { libraryApi } from '../lib/libraryApi'
import type {
  QaReviewBookResponse,
  QaReviewCandidate,
  QaReviewFilter,
  QaReviewItem,
  QaReviewOverviewResponse,
} from '../lib/libraryTypes'

export function useQaReview() {
  const overview = ref<QaReviewOverviewResponse | null>(null)
  const showOverview = ref(false)
  const bookKey = ref('')
  const bookData = ref<QaReviewBookResponse | null>(null)
  const loading = ref(false)
  const saving = ref(false)
  const rematching = ref(false)
  const error = ref('')

  const statusFilter = ref<QaReviewFilter>('all')
  const blockFilter = ref('')
  const query = ref('')
  const activeUnitId = ref('')
  const noteDraft = ref('')

  const linking = ref(false)
  const candQuery = ref('')
  const candidates = ref<QaReviewCandidate[]>([])
  const candLoading = ref(false)
  const previewCandId = ref('')

  const message = ref('在左侧选择书目开始审核题答匹配')
  const warning = ref(false)

  let loadEpoch = 0

  function notify(text: string, isWarning = false) {
    message.value = text
    warning.value = isWarning
  }

  const items = computed<QaReviewItem[]>(() => bookData.value?.items ?? [])

  const activeIndex = computed(() =>
    items.value.findIndex((it) => it.unit_id === activeUnitId.value),
  )

  const activeItem = computed<QaReviewItem | null>(() => {
    if (!items.value.length) return null
    const idx = activeIndex.value
    return idx >= 0 ? items.value[idx] : items.value[0]
  })

  function selectUnit(item: QaReviewItem | null) {
    activeUnitId.value = item ? item.unit_id : ''
    noteDraft.value = item ? item.review_note : ''
    linking.value = false
    candidates.value = []
    previewCandId.value = ''
  }

  async function loadOverview() {
    try {
      overview.value = await libraryApi.qaOverview()
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true)
    }
  }

  async function loadBook(nextBook = bookKey.value, preserveSelection = false) {
    if (!nextBook) return
    const changedBook = nextBook !== bookKey.value
    bookKey.value = nextBook
    if (changedBook) {
      blockFilter.value = ''
      query.value = ''
    }
    const epoch = ++loadEpoch
    loading.value = true
    error.value = ''
    try {
      const res = await libraryApi.qaBook(
        nextBook,
        statusFilter.value,
        blockFilter.value,
        query.value,
        300,
        0,
      )
      if (epoch !== loadEpoch) return
      bookData.value = res
      showOverview.value = false
      if (preserveSelection && activeUnitId.value) {
        const hit = res.items.find((x) => x.unit_id === activeUnitId.value)
        if (hit) {
          noteDraft.value = hit.review_note
          return
        }
      }
      selectUnit(res.items[0] ?? null)
    } catch (e) {
      if (epoch !== loadEpoch) return
      error.value = e instanceof Error ? e.message : String(e)
      bookData.value = null
      selectUnit(null)
    } finally {
      if (epoch === loadEpoch) loading.value = false
    }
  }

  async function ensureLoaded(activeBook = '') {
    if (!overview.value) await loadOverview()
    if (activeBook && activeBook !== bookKey.value) {
      await loadBook(activeBook, false)
    } else if (!bookKey.value && overview.value?.books.length) {
      const pick =
        overview.value.books.find((b) => !b.is_answer_book && b.suspect > 0) ||
        overview.value.books.find((b) => !b.is_answer_book && b.questions > 0) ||
        overview.value.books[0]
      if (pick) await loadBook(pick.book_key, false)
    }
  }

  function step(delta: number) {
    if (!items.value.length) return
    const cur = activeIndex.value >= 0 ? activeIndex.value : 0
    const next = Math.max(0, Math.min(items.value.length - 1, cur + delta))
    selectUnit(items.value[next] ?? null)
  }

  function nextPending() {
    if (!items.value.length) return
    const start = activeIndex.value >= 0 ? activeIndex.value + 1 : 0
    for (let offset = 0; offset < items.value.length; offset++) {
      const it = items.value[(start + offset) % items.value.length]
      if (it.review_status === 'suspect' || it.review_status === 'unmatched') {
        selectUnit(it)
        return
      }
    }
    notify('当前筛选列表中没有待审疑似或未匹配题目')
  }

  async function applyReview(
    status: 'confirmed' | 'rejected' | 'manual' | 'reset',
    overrideAnsUnitId?: string,
    autoAdvance = false,
  ) {
    const cur = activeItem.value
    if (!cur || saving.value) return
    saving.value = true
    try {
      const res = await libraryApi.qaSave({
        unit_id: cur.unit_id,
        status,
        override_ans_unit_id: overrideAnsUnitId,
        note: noteDraft.value,
      })
      if (bookData.value) {
        bookData.value.summary = res.summary
        const idx = bookData.value.items.findIndex((x) => x.unit_id === cur.unit_id)
        if (idx >= 0 && res.item) {
          bookData.value.items[idx] = res.item
          noteDraft.value = res.item.review_note
        }
      }
      if (overview.value) {
        const ob = overview.value.books.find((b) => b.book_key === cur.book_key)
        if (ob) Object.assign(ob, res.summary)
      }
      linking.value = false
      const labelMap = {
        confirmed: '已确认匹配正确',
        rejected: '已标为错误并解绑',
        manual: '已人工改绑新答案',
        reset: '已还原为自动匹配',
      }
      notify(`${cur.label}：${labelMap[status]}`)
      if (autoAdvance) step(1)
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true)
    } finally {
      saving.value = false
    }
  }

  async function openRelink() {
    const cur = activeItem.value
    if (!cur) return
    linking.value = true
    candQuery.value = ''
    await searchCandidates('')
  }

  async function searchCandidates(q = candQuery.value) {
    const cur = activeItem.value
    if (!cur) return
    candQuery.value = q
    candLoading.value = true
    try {
      const res = await libraryApi.qaCandidates(cur.unit_id, q)
      candidates.value = res.candidates
      previewCandId.value = res.candidates[0]?.unit_id ?? ''
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true)
    } finally {
      candLoading.value = false
    }
  }

  async function rematchCurrentBook() {
    if (!bookKey.value || rematching.value) return
    rematching.value = true
    try {
      const res = await libraryApi.qaRematch(bookKey.value)
      await loadBook(bookKey.value, true)
      await loadOverview()
      notify(`已按最新边界遮罩重跑本书：${res.summary.questions} 题，匹配 ${res.summary.matched} 对`)
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true)
    } finally {
      rematching.value = false
    }
  }

  function key(e: KeyboardEvent) {
    if (e.ctrlKey || e.metaKey || e.altKey) return
    const k = e.key.toLowerCase()
    if (k === 'j' || e.key === 'ArrowDown') {
      e.preventDefault()
      step(1)
    } else if (k === 'k' || e.key === 'ArrowUp') {
      e.preventDefault()
      step(-1)
    } else if (k === 'n') {
      e.preventDefault()
      nextPending()
    } else if (k === 'c') {
      e.preventDefault()
      void applyReview('confirmed', undefined, true)
    } else if (k === 'x') {
      e.preventDefault()
      void applyReview('rejected', undefined, false)
    } else if (k === 'l') {
      e.preventDefault()
      if (linking.value) linking.value = false
      else void openRelink()
    } else if (k === 'escape' && linking.value) {
      e.preventDefault()
      linking.value = false
    }
  }

  return reactive({
    overview,
    showOverview,
    bookKey,
    bookData,
    items,
    activeIndex,
    activeItem,
    activeUnitId,
    noteDraft,
    loading,
    saving,
    rematching,
    error,
    statusFilter,
    blockFilter,
    query,
    linking,
    candQuery,
    candidates,
    candLoading,
    previewCandId,
    message,
    warning,
    notify,
    selectUnit,
    loadOverview,
    loadBook,
    ensureLoaded,
    step,
    nextPending,
    applyReview,
    openRelink,
    searchCandidates,
    rematchCurrentBook,
    key,
  })
}
