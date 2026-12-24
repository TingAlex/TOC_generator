import { computed, reactive, ref } from 'vue'
import { libraryApi } from '../lib/libraryApi'
import type {
  ChunkBlockSceneResponse,
  ChunkJobStatus,
  ChunkLayoutMode,
  LogicalChunkBookResponse,
  LogicalChunkItem,
  LogicalChunkOverviewResponse,
  LogicalChunkReviewStatus,
  LogicalChunkType,
  LogicalChunkTypeFilter,
} from '../lib/libraryTypes'

const TYPE_GROUPS: Record<string, LogicalChunkType[]> = {
  examples: ['worked_example', 'inline_demo'],
  concepts: ['concept_explain', 'concept_theorem', 'concept_framework', 'chapter_intro', 'section_header'],
  methods: ['method_summary', 'method_note', 'pitfall_warning'],
  exercises: ['variant_problem', 'exercise'],
  noise: ['noise'],
}

export function useChunkReview() {
  const overview = ref<LogicalChunkOverviewResponse | null>(null)
  const showOverview = ref(false)
  const bookKey = ref('')
  const bookData = ref<LogicalChunkBookResponse | null>(null)
  const scene = ref<ChunkBlockSceneResponse | null>(null)
  const loading = ref(false)
  const sceneLoading = ref(false)
  const saving = ref(false)
  const error = ref('')

  const typeFilter = ref<LogicalChunkTypeFilter>('all')
  const statusFilter = ref<'all' | 'pending' | LogicalChunkReviewStatus>('all')
  const blockId = ref('')
  const query = ref('')

  // PDF Canvas state (MarginNote-style direct editing on intact PDF pages)
  const currentPage = ref(1)
  const perScreen = ref(2)
  const step = ref(1)
  const zoom = ref(100)
  const fitWidth = ref(true)
  const mode = ref<'box' | 'browse'>('box')
  const showAtoms = ref(false)
  const hideNoise = ref(true)
  const drawMode = ref<'none' | 'new-chunk' | 'add-region'>('none')

  const selectedChunkIds = ref<string[]>([])
  const activeRegionIdx = ref(0)
  const selectedAtomIds = ref<number[]>([])
  const hoveredChunkId = ref<string | null>(null)
  const flashChunkId = ref<string | null>(null)

  const noteDraft = ref('')
  const labelDraft = ref('')
  const titleDraft = ref('')
  const showOcrText = ref(false)

  const editingRule = ref(false)
  const ruleModeDraft = ref<ChunkLayoutMode>('single')
  const ruleTextDraft = ref('')
  const savingRule = ref(false)

  const job = ref<ChunkJobStatus | null>(null)
  let jobTimer: number | null = null
  let loadEpoch = 0
  let sceneEpoch = 0
  let flashTimer: number | null = null

  const message = ref('在左侧选择书目或章节，在教辅 PDF 原页上直接查看与调整逻辑组块')
  const warning = ref(false)

  function notify(text: string, isWarning = false) {
    message.value = text
    warning.value = isWarning
  }

  const allSceneChunks = computed<LogicalChunkItem[]>(() => scene.value?.chunks ?? [])

  const filteredChunks = computed<LogicalChunkItem[]>(() => {
    const q = query.value.trim().toLowerCase()
    return allSceneChunks.value.filter((it) => {
      if (hideNoise.value && it.chunk_type === 'noise' && typeFilter.value !== 'noise') return false
      if (typeFilter.value !== 'all') {
        const grp = TYPE_GROUPS[typeFilter.value]
        if (grp ? !grp.includes(it.chunk_type) : it.chunk_type !== typeFilter.value) return false
      }
      if (statusFilter.value === 'needs_review') {
        if (it.review_status !== 'needs_review' && !it.audit_flags.includes('needs_review')) return false
      } else if (statusFilter.value !== 'all') {
        if (it.review_status !== statusFilter.value) return false
      }
      if (q) {
        const hay = `${it.label} ${it.title} ${it.plain_text}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
  })

  const activeChunk = computed<LogicalChunkItem | null>(() => {
    if (!selectedChunkIds.value.length) return null
    const id = selectedChunkIds.value[0]
    return allSceneChunks.value.find((c) => c.chunk_id === id) ?? null
  })

  const blocks = computed(() => bookData.value?.blocks ?? [])
  const currentBlockIndex = computed(() => blocks.value.findIndex((b) => b.block_id === blockId.value))
  const canPrevBlock = computed(() => currentBlockIndex.value > 0)
  const canNextBlock = computed(() => currentBlockIndex.value >= 0 && currentBlockIndex.value < blocks.value.length - 1)

  function syncDrafts(item: LogicalChunkItem | null) {
    noteDraft.value = item ? item.review_note : ''
    labelDraft.value = item ? item.label : ''
    titleDraft.value = item ? item.title : ''
  }

  function flash(cid: string) {
    flashChunkId.value = cid
    if (flashTimer !== null) window.clearTimeout(flashTimer)
    flashTimer = window.setTimeout(() => {
      flashChunkId.value = null
    }, 1400)
  }

  function jumpToChunk(item: LogicalChunkItem | null, regionIdx = 0) {
    if (!item) {
      selectedChunkIds.value = []
      syncDrafts(null)
      return
    }
    selectedAtomIds.value = []
    drawMode.value = 'none'
    selectedChunkIds.value = [item.chunk_id]
    activeRegionIdx.value = Math.max(0, Math.min(Math.max(0, item.regions.length - 1), regionIdx))
    syncDrafts(item)
    const targetPage = item.regions[activeRegionIdx.value]?.rel_page || item.start_page || 1
    if (targetPage < currentPage.value || targetPage >= currentPage.value + perScreen.value) {
      currentPage.value = targetPage
    }
    flash(item.chunk_id)
  }

  function selectChunkPiece(cid: string, regionIdx: number, multi: boolean) {
    selectedAtomIds.value = []
    if (multi) {
      const idx = selectedChunkIds.value.indexOf(cid)
      if (idx >= 0) {
        selectedChunkIds.value = selectedChunkIds.value.filter((x) => x !== cid)
      } else {
        selectedChunkIds.value = [...selectedChunkIds.value, cid]
      }
      activeRegionIdx.value = regionIdx
      syncDrafts(activeChunk.value)
      return
    }
    selectedChunkIds.value = [cid]
    activeRegionIdx.value = regionIdx
    syncDrafts(activeChunk.value)
  }

  function toggleAtom(atomId: number, multi: boolean) {
    if (multi) {
      if (selectedAtomIds.value.includes(atomId)) {
        selectedAtomIds.value = selectedAtomIds.value.filter((x) => x !== atomId)
      } else {
        selectedAtomIds.value = [...selectedAtomIds.value, atomId]
      }
    } else if (selectedAtomIds.value.length === 1 && selectedAtomIds.value[0] === atomId) {
      selectedAtomIds.value = []
    } else {
      selectedAtomIds.value = [atomId]
    }
  }

  function marqueeAtoms(atomIds: number[], replace: boolean, subtract: boolean) {
    if (subtract) {
      const rem = new Set(atomIds)
      selectedAtomIds.value = selectedAtomIds.value.filter((x) => !rem.has(x))
      return
    }
    if (replace) {
      selectedAtomIds.value = Array.from(new Set(atomIds))
    } else {
      selectedAtomIds.value = Array.from(new Set([...selectedAtomIds.value, ...atomIds]))
    }
  }

  function marqueeChunks(chunkIds: string[]) {
    selectedAtomIds.value = []
    selectedChunkIds.value = Array.from(new Set(chunkIds))
    activeRegionIdx.value = 0
    syncDrafts(activeChunk.value)
  }

  function clearSelection() {
    selectedChunkIds.value = []
    selectedAtomIds.value = []
    drawMode.value = 'none'
    syncDrafts(null)
  }

  function updateSummary(bk: string, summary: LogicalChunkBookResponse['summary']) {
    if (bookData.value && bookData.value.book_key === bk) {
      bookData.value.summary = summary
    }
    if (scene.value && scene.value.book_key === bk) {
      scene.value.summary = summary
    }
    if (overview.value) {
      const row = overview.value.books.find((b) => b.book_key === bk)
      if (row) Object.assign(row, summary)
    }
  }

  async function loadScene(bk = bookKey.value, bid = blockId.value, keepSelection = false) {
    if (!bk || !bid) {
      scene.value = null
      return
    }
    const changed = bid !== blockId.value || bk !== scene.value?.book_key
    blockId.value = bid
    const epoch = ++sceneEpoch
    sceneLoading.value = true
    try {
      const res = await libraryApi.chunksScene(bk, bid)
      if (epoch !== sceneEpoch) return
      scene.value = res
      updateSummary(bk, res.summary)
      const blkRow = bookData.value?.blocks.find((b) => b.block_id === bid)
      if (blkRow) {
        blkRow.chunk_count = res.chunks.length
        blkRow.chunked = res.chunks.length > 0
      }
      if (changed) {
        currentPage.value = 1
        drawMode.value = 'none'
        selectedAtomIds.value = []
      }
      if (keepSelection && selectedChunkIds.value.length) {
        const valid = selectedChunkIds.value.filter((id) => res.chunks.some((c) => c.chunk_id === id))
        selectedChunkIds.value = valid
        syncDrafts(activeChunk.value)
      } else {
        selectedChunkIds.value = []
        syncDrafts(null)
      }
    } catch (e) {
      if (epoch !== sceneEpoch) return
      notify(e instanceof Error ? e.message : String(e), true)
    } finally {
      if (epoch === sceneEpoch) sceneLoading.value = false
    }
  }

  async function loadOverview() {
    try {
      overview.value = await libraryApi.chunksOverview()
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true)
    }
  }

  function stopPolling() {
    if (jobTimer !== null) {
      window.clearInterval(jobTimer)
      jobTimer = null
    }
  }

  async function pollJob(targetBook = bookKey.value) {
    if (!targetBook) return
    try {
      const status = await libraryApi.chunkJob(targetBook)
      if (targetBook !== bookKey.value) return
      const wasRunning = job.value?.running
      job.value = status
      if (!status.running) {
        stopPolling()
        if (wasRunning) {
          await loadBook(targetBook, true)
          await loadOverview()
          notify(
            status.error
              ? `切块完成（有异常：${status.error}）`
              : `切块完成：共处理 ${status.done_blocks}/${status.total_blocks} 个章节块`,
            Boolean(status.error),
          )
        }
      }
    } catch {
      stopPolling()
    }
  }

  function startPolling(targetBook: string) {
    stopPolling()
    jobTimer = window.setInterval(() => void pollJob(targetBook), 2000)
  }

  async function loadBook(nextBook = bookKey.value, preserveBlock = false) {
    if (!nextBook) return
    const changedBook = nextBook !== bookKey.value
    bookKey.value = nextBook
    if (changedBook) {
      query.value = ''
      editingRule.value = false
      stopPolling()
      job.value = null
      blockId.value = ''
      scene.value = null
      clearSelection()
    }
    const epoch = ++loadEpoch
    loading.value = true
    error.value = ''
    try {
      const res = await libraryApi.chunksBook(nextBook, 'all', 'all', '', '', 1, 0)
      if (epoch !== loadEpoch) return
      bookData.value = res
      ruleModeDraft.value = res.rule_card.layout_mode
      ruleTextDraft.value = res.rule_card.rule_text
      showOverview.value = false

      let pickBid = preserveBlock && blockId.value && res.blocks.some((b) => b.block_id === blockId.value)
        ? blockId.value
        : ''
      if (!pickBid) {
        pickBid =
          res.blocks.find((b) => b.chunked)?.block_id ||
          res.blocks[0]?.block_id ||
          ''
      }
      if (pickBid) await loadScene(nextBook, pickBid, preserveBlock)
      if (changedBook) {
        const j = await libraryApi.chunkJob(nextBook)
        if (epoch === loadEpoch) {
          job.value = j
          if (j.running) startPolling(nextBook)
        }
      }
    } catch (e) {
      if (epoch !== loadEpoch) return
      error.value = e instanceof Error ? e.message : String(e)
      bookData.value = null
      scene.value = null
    } finally {
      if (epoch === loadEpoch) loading.value = false
    }
  }

  async function ensureLoaded(activeBook = '') {
    if (!overview.value) await loadOverview()
    if (!bookKey.value && overview.value?.books.length) {
      const pick =
        overview.value.books.find((b) => b.chunked_blocks > 0) ||
        (activeBook ? overview.value.books.find((b) => b.book_key === activeBook) : null) ||
        overview.value.books[0]
      if (pick) await loadBook(pick.book_key, false)
    } else if (activeBook && activeBook !== bookKey.value && overview.value?.books.some((b) => b.book_key === activeBook && b.chunked_blocks > 0)) {
      await loadBook(activeBook, false)
    }
  }

  function stepBlock(delta: -1 | 1) {
    const idx = currentBlockIndex.value
    if (idx < 0) return
    const next = blocks.value[idx + delta]
    if (next) void loadScene(bookKey.value, next.block_id, false)
  }

  function stepChunk(delta: -1 | 1) {
    if (!filteredChunks.value.length) return
    const curIdx = filteredChunks.value.findIndex((c) => c.chunk_id === activeChunk.value?.chunk_id)
    const nextIdx = Math.max(0, Math.min(filteredChunks.value.length - 1, (curIdx < 0 ? 0 : curIdx) + delta))
    jumpToChunk(filteredChunks.value[nextIdx] ?? null)
  }

  function nextNeedsReview() {
    const list = allSceneChunks.value
    if (!list.length) return
    const curIdx = list.findIndex((c) => c.chunk_id === activeChunk.value?.chunk_id)
    for (let off = 1; off <= list.length; off++) {
      const c = list[(Math.max(0, curIdx) + off) % list.length]
      if (c.review_status === 'needs_review' || c.audit_flags.includes('needs_review')) {
        jumpToChunk(c)
        return
      }
    }
    notify('当前章节没有待复核组块')
  }

  async function mutate(fn: () => Promise<string>) {
    if (saving.value) return
    saving.value = true
    try {
      const msg = await fn()
      notify(msg)
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true)
    } finally {
      saving.value = false
    }
  }

  const resizeRegion = (chunkId: string, regionIdx: number, bboxNorm: [number, number, number, number]) =>
    mutate(async () => {
      const res = await libraryApi.chunkUpdateRegion(chunkId, regionIdx, bboxNorm)
      if (scene.value) {
        const idx = scene.value.chunks.findIndex((c) => c.chunk_id === chunkId)
        if (idx >= 0) scene.value.chunks[idx] = res.item
      }
      updateSummary(res.item.book_key, res.summary)
      return `已调整框边界：${res.item.label || res.item.title || res.item.chunk_id}`
    })

  const manualDraw = (relPage: number, bboxNorm: [number, number, number, number]) =>
    mutate(async () => {
      if (drawMode.value === 'add-region' && activeChunk.value) {
        const cid = activeChunk.value.chunk_id
        const res = await libraryApi.chunkAddRegion(cid, relPage, bboxNorm)
        if (scene.value) {
          const idx = scene.value.chunks.findIndex((c) => c.chunk_id === cid)
          if (idx >= 0) scene.value.chunks[idx] = res.item
        }
        activeRegionIdx.value = res.item.regions.length - 1
        drawMode.value = 'none'
        updateSummary(res.item.book_key, res.summary)
        return `已为「${res.item.label || res.item.title}」补画第 ${res.item.regions.length} 个区域`
      }
      const res = await libraryApi.chunkCreate({
        book: bookKey.value,
        block: blockId.value,
        chunk_type: 'worked_example',
        label: '手绘块',
        manual_region: { rel_page: relPage, bbox_norm: bboxNorm },
      })
      drawMode.value = 'none'
      await loadScene(bookKey.value, blockId.value, false)
      selectedChunkIds.value = [res.item.chunk_id]
      activeRegionIdx.value = 0
      syncDrafts(res.item)
      updateSummary(bookKey.value, res.summary)
      return `已创建手绘组块（P.${relPage}）`
    })

  const createFromAtoms = (chunkType: LogicalChunkType) =>
    mutate(async () => {
      const ids = [...selectedAtomIds.value]
      if (!ids.length) return '请先选择 OCR 原子'
      const res = await libraryApi.chunkCreate({
        book: bookKey.value,
        block: blockId.value,
        chunk_type: chunkType,
        atom_ids: ids,
      })
      selectedAtomIds.value = []
      await loadScene(bookKey.value, blockId.value, false)
      selectedChunkIds.value = [res.item.chunk_id]
      activeRegionIdx.value = 0
      syncDrafts(res.item)
      updateSummary(bookKey.value, res.summary)
      return `已由 ${ids.length} 个原子创建新组块`
    })

  const appendSelectedAtomsToActive = () =>
    mutate(async () => {
      if (!activeChunk.value || !selectedAtomIds.value.length) return '请先选中目标组块和 OCR 原子'
      const cid = activeChunk.value.chunk_id
      const ids = [...selectedAtomIds.value]
      await libraryApi.chunkAppendAtoms(cid, ids)
      selectedAtomIds.value = []
      await loadScene(bookKey.value, blockId.value, true)
      return `已将 ${ids.length} 个原子并入当前组块`
    })

  const mergeSelectedChunks = () =>
    mutate(async () => {
      if (selectedChunkIds.value.length < 2) return '请先按住 Shift/Ctrl 多选至少 2 个组块'
      const res = await libraryApi.chunkMergeMany([...selectedChunkIds.value])
      await loadScene(bookKey.value, blockId.value, false)
      selectedChunkIds.value = [res.item.chunk_id]
      activeRegionIdx.value = 0
      syncDrafts(res.item)
      updateSummary(bookKey.value, res.summary)
      return `已合并 ${res.removed_chunk_ids.length + 1} 个组块`
    })

  const deleteRegion = (chunkId: string, regionIdx: number) =>
    mutate(async () => {
      const res = await libraryApi.chunkDeleteRegion(chunkId, regionIdx)
      await loadScene(bookKey.value, blockId.value, !res.deleted)
      if (!res.deleted) {
        activeRegionIdx.value = Math.max(0, regionIdx - 1)
      } else {
        clearSelection()
      }
      updateSummary(bookKey.value, res.summary)
      return res.deleted ? '已移除最后一个框并删除该组块' : '已删除选中区域框'
    })

  const deleteChunk = (chunkId: string) =>
    mutate(async () => {
      const res = await libraryApi.chunkDelete(chunkId)
      clearSelection()
      await loadScene(bookKey.value, blockId.value, false)
      updateSummary(bookKey.value, res.summary)
      return '已删除该逻辑组块'
    })

  const updateChunk = (
    chunkId: string,
    patch: {
      review_status?: LogicalChunkReviewStatus
      chunk_type?: LogicalChunkType
      label?: string
      title?: string
      review_note?: string
    },
    autoAdvance = false,
  ) =>
    mutate(async () => {
      const res = await libraryApi.chunkUpdate({ chunk_id: chunkId, ...patch })
      if (scene.value) {
        const idx = scene.value.chunks.findIndex((c) => c.chunk_id === chunkId)
        if (idx >= 0) scene.value.chunks[idx] = res.item
      }
      if (activeChunk.value?.chunk_id === chunkId) syncDrafts(res.item)
      updateSummary(res.item.book_key, res.summary)
      if (autoAdvance) stepChunk(1)
      return `已更新：${res.item.label || res.item.title || res.item.chunk_id}`
    })

  async function saveRule(andRerunBlock = false) {
    if (!bookKey.value || savingRule.value) return
    savingRule.value = true
    try {
      const res = await libraryApi.saveChunkRule(bookKey.value, ruleModeDraft.value, ruleTextDraft.value)
      if (bookData.value) bookData.value.rule_card = res.rule_card
      if (scene.value) scene.value.rule_card = res.rule_card
      notify('已保存本书规则卡覆盖配置')
      if (andRerunBlock && blockId.value) await runChunking(blockId.value, true)
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true)
    } finally {
      savingRule.value = false
    }
  }

  async function runChunking(targetBlock = '', force = false) {
    if (!bookKey.value) return
    try {
      const res = await libraryApi.chunkRun(bookKey.value, targetBlock, force)
      job.value = res.job
      startPolling(bookKey.value)
      notify(targetBlock ? `正在后台重跑章节块 [${targetBlock}]…` : '正在后台运行本书未切块章节…')
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true)
    }
  }

  function key(e: KeyboardEvent) {
    if (e.ctrlKey || e.metaKey || e.altKey) return
    const k = e.key.toLowerCase()
    if (k === 'escape') {
      if (drawMode.value !== 'none') {
        e.preventDefault()
        drawMode.value = 'none'
      } else if (editingRule.value) {
        e.preventDefault()
        editingRule.value = false
      } else if (selectedAtomIds.value.length || selectedChunkIds.value.length) {
        e.preventDefault()
        clearSelection()
      }
    } else if (k === 'j') {
      e.preventDefault()
      stepChunk(1)
    } else if (k === 'k') {
      e.preventDefault()
      stepChunk(-1)
    } else if (k === 'n') {
      e.preventDefault()
      nextNeedsReview()
    } else if (k === 'c' && activeChunk.value) {
      e.preventDefault()
      void updateChunk(activeChunk.value.chunk_id, { review_status: 'confirmed', review_note: noteDraft.value }, true)
    } else if (k === 'm' && selectedChunkIds.value.length >= 2) {
      e.preventDefault()
      void mergeSelectedChunks()
    } else if (k === 'x' && activeChunk.value) {
      e.preventDefault()
      void updateChunk(activeChunk.value.chunk_id, { chunk_type: 'noise', review_status: 'edited' }, false)
    }
  }

  return reactive({
    overview,
    showOverview,
    bookKey,
    bookData,
    scene,
    blocks,
    allSceneChunks,
    filteredChunks,
    activeChunk,
    canPrevBlock,
    canNextBlock,
    loading,
    sceneLoading,
    saving,
    error,
    typeFilter,
    statusFilter,
    blockId,
    query,
    currentPage,
    perScreen,
    step,
    zoom,
    fitWidth,
    mode,
    showAtoms,
    hideNoise,
    drawMode,
    selectedChunkIds,
    activeRegionIdx,
    selectedAtomIds,
    hoveredChunkId,
    flashChunkId,
    noteDraft,
    labelDraft,
    titleDraft,
    showOcrText,
    editingRule,
    ruleModeDraft,
    ruleTextDraft,
    savingRule,
    job,
    message,
    warning,
    notify,
    loadOverview,
    loadBook,
    loadScene,
    ensureLoaded,
    stepBlock,
    stepChunk,
    nextNeedsReview,
    jumpToChunk,
    selectChunkPiece,
    toggleAtom,
    marqueeAtoms,
    marqueeChunks,
    clearSelection,
    resizeRegion,
    manualDraw,
    createFromAtoms,
    appendSelectedAtomsToActive,
    mergeSelectedChunks,
    deleteRegion,
    deleteChunk,
    updateChunk,
    saveRule,
    runChunking,
    stopPolling,
    key,
  })
}
