import { reactive, ref } from 'vue'
import { libraryApi, LibraryApiError } from '../lib/libraryApi'
import type {
  BasketExportResult,
  BasketItem,
  BlockExpertDetail,
  BlockSelection,
  LibBookDetail,
  LibHealth,
  MatchedBlock,
  OcrStatus,
  OneNoteBinding,
  ShelfPlanResponse,
  VirtualBlock,
} from '../lib/libraryTypes'
import { clamp } from '../lib/geometry'

const BASKET_KEY = 'tocgen_prep_basket_v1'
export type LibrarySubView = 'search' | 'book' | 'bindings'
export type InspectorTab = 'detail' | 'basket'

function loadStoredBasket(): BasketItem[] {
  try {
    const raw = localStorage.getItem(BASKET_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed)
      ? parsed.filter((x) => x && typeof x.book_key === 'string' && typeof x.block_uid === 'string')
      : []
  } catch {
    return []
  }
}

function saveStoredBasket(items: BasketItem[]) {
  try {
    localStorage.setItem(BASKET_KEY, JSON.stringify(items))
  } catch {}
}

export function useLibrary() {
  const health = ref<LibHealth | null>(null)
  const ocrStatus = ref<OcrStatus | null>(null)
  const subView = ref<LibrarySubView>('search')
  const inspectorTab = ref<InspectorTab>('detail')

  const query = ref('')
  const topic = ref('')
  const shelf = ref<ShelfPlanResponse | null>(null)
  const searching = ref(false)
  const searchError = ref('')

  const currentBookDetail = ref<LibBookDetail | null>(null)
  const loadingBook = ref(false)
  const bookError = ref('')
  const bindings = ref<OneNoteBinding[]>([])
  const loadingBindings = ref(false)

  const selected = ref<BlockSelection | null>(null)
  const previewPage = ref(1)
  const expertDetail = ref<BlockExpertDetail | null>(null)
  const loadingExpert = ref(false)

  const basket = ref<BasketItem[]>(loadStoredBasket())
  const basketTitle = ref('专题备课讲义')
  const exportingBasket = ref(false)
  const lastExport = ref<BasketExportResult | null>(null)

  const message = ref('搜索知识点或在左侧选一本书浏览虚拟块')
  const warning = ref(false)
  const fallbackPdfPath = ref('')
  const busy = ref(false)

  let loadedMeta = false
  let expertEpoch = 0

  function notify(text: string, isWarning = false, pdfPath = '') {
    message.value = text
    warning.value = isWarning
    fallbackPdfPath.value = pdfPath
  }

  async function refreshStatus() {
    const [h, ocr, b] = await Promise.allSettled([
      libraryApi.health(),
      libraryApi.ocrStatus(),
      libraryApi.bindings(),
    ])
    if (h.status === 'fulfilled') health.value = h.value
    if (ocr.status === 'fulfilled') ocrStatus.value = ocr.value
    if (b.status === 'fulfilled') bindings.value = b.value.bindings
    loadedMeta = true
  }

  async function ensureLoaded(activeBook = '') {
    if (!loadedMeta) await refreshStatus()
    if (activeBook && currentBookDetail.value?.book_key !== activeBook) {
      await openBook(activeBook, false)
    }
  }

  async function openBook(bookKey: string, switchTab = true) {
    if (!bookKey) return
    if (switchTab) subView.value = 'book'
    loadingBook.value = true
    bookError.value = ''
    try {
      const detail = await libraryApi.book(bookKey)
      currentBookDetail.value = detail
      if ((!selected.value || (switchTab && selected.value.book_key !== detail.book_key)) && detail.blocks.length) {
        await selectBlock(fromVirtualBlock(detail.blocks[0], detail.book_key, detail.title))
      }
    } catch (e) {
      bookError.value = e instanceof Error ? e.message : String(e)
      currentBookDetail.value = null
    } finally {
      loadingBook.value = false
    }
  }

  async function search(nextQuery = query.value, nextTopic = topic.value) {
    const q = nextQuery.trim()
    query.value = q
    topic.value = nextTopic
    if (!q) {
      notify('请输入要检索的专题或知识点（如：定点定值）', true)
      return
    }
    subView.value = 'search'
    searching.value = true
    searchError.value = ''
    try {
      const result = await libraryApi.plan(q, nextTopic)
      shelf.value = result
      notify(`共命中 ${result.books.length} 本教辅`)
      const firstBook = result.books[0]
      const firstBlock = firstBook?.matched_blocks[0]
      if (firstBook && firstBlock) {
        await selectBlock(fromMatchedBlock(firstBlock, firstBook.book_key, firstBook.title))
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      searchError.value = msg
      notify('检索失败：' + msg, true)
    } finally {
      searching.value = false
    }
  }

  async function selectBlock(sel: BlockSelection) {
    selected.value = sel
    previewPage.value = 1
    inspectorTab.value = 'detail'
    expertDetail.value = null
    const epoch = ++expertEpoch
    loadingExpert.value = true
    try {
      const detail = await libraryApi.expertBlock(sel.book_key, sel.block_uid || sel.block_id)
      if (epoch === expertEpoch) expertDetail.value = detail
    } catch {
      if (epoch === expertEpoch) expertDetail.value = null
    } finally {
      if (epoch === expertEpoch) loadingExpert.value = false
    }
  }

  function stepPreviewPage(delta: number) {
    if (!selected.value) return
    previewPage.value = clamp(previewPage.value + delta, 1, Math.max(1, selected.value.page_count))
  }

  function inBasket(bookKey: string, blockUid: string) {
    return basket.value.some((x) => x.book_key === bookKey && x.block_uid === blockUid)
  }

  function addToBasket(item: BasketItem) {
    if (inBasket(item.book_key, item.block_uid)) {
      notify(`「${item.title}」已在备课篮中`)
      return
    }
    basket.value = [...basket.value, { ...item }]
    saveStoredBasket(basket.value)
    notify(`已加入备课篮：${item.book_title} · ${item.title}`)
  }

  function removeFromBasket(bookKey: string, blockUid: string) {
    basket.value = basket.value.filter((x) => !(x.book_key === bookKey && x.block_uid === blockUid))
    saveStoredBasket(basket.value)
  }

  function moveBasket(idx: number, delta: number) {
    const next = idx + delta
    if (next < 0 || next >= basket.value.length) return
    const copy = [...basket.value]
    const [item] = copy.splice(idx, 1)
    copy.splice(next, 0, item)
    basket.value = copy
    saveStoredBasket(basket.value)
  }

  function clearBasket() {
    basket.value = []
    lastExport.value = null
    saveStoredBasket([])
  }

  async function exportBasket() {
    if (!basket.value.length || exportingBasket.value) return
    exportingBasket.value = true
    try {
      const result = await libraryApi.exportBasket(
        basket.value.map((x) => ({ book: x.book_key, block: x.block_uid })),
        basketTitle.value,
      )
      lastExport.value = result
      notify(`已合并导出 ${result.block_count} 个知识块（共 ${result.total_pages} 页）`, false, result.pdf_path)
    } catch (e) {
      notify('合并导出失败：' + (e instanceof Error ? e.message : String(e)), true)
    } finally {
      exportingBasket.value = false
    }
  }

  function basketSummaryText() {
    const lines = [basketTitle.value.trim() || '专题备课讲义', '']
    basket.value.forEach((item, i) => {
      lines.push(
        `${String(i + 1).padStart(2, '0')}. [${item.book_title}] ${item.block_id} ${item.title} (p${item.printed_start}–${item.printed_end}, ${item.page_count}页)`,
      )
    })
    return lines.join('\n')
  }

  function syncBindingRecord(bookKey: string, blockUid: string, binding: OneNoteBinding | null) {
    if (selected.value?.book_key === bookKey && selected.value.block_uid === blockUid) {
      selected.value = { ...selected.value, binding }
    }
    if (currentBookDetail.value?.book_key === bookKey) {
      currentBookDetail.value = {
        ...currentBookDetail.value,
        blocks: currentBookDetail.value.blocks.map((b) =>
          b.block_uid === blockUid ? { ...b, binding } : b,
        ),
        detached_bindings: binding
          ? currentBookDetail.value.detached_bindings
          : currentBookDetail.value.detached_bindings.filter((d) => d.block_uid !== blockUid),
      }
    }
    if (shelf.value) {
      shelf.value = {
        ...shelf.value,
        books: shelf.value.books.map((bk) =>
          bk.book_key !== bookKey
            ? bk
            : {
                ...bk,
                matched_blocks: bk.matched_blocks.map((mb) =>
                  mb.block_uid === blockUid ? { ...mb, binding } : mb,
                ),
              },
        ),
      }
    }
  }

  async function runOneNote(task: () => Promise<void>) {
    if (busy.value) return
    busy.value = true
    fallbackPdfPath.value = ''
    try {
      await task()
      await refreshStatus()
    } catch (e) {
      if (e instanceof LibraryApiError) {
        notify(e.message, true, e.pdfPath || '')
      } else {
        notify(e instanceof Error ? e.message : String(e), true)
      }
    } finally {
      busy.value = false
    }
  }

  const exportSelectedBlock = () =>
    runOneNote(async () => {
      const sel = selected.value
      if (!sel) return
      const res = await libraryApi.exportBlock(sel.book_key, sel.block_uid || sel.block_id)
      notify(`已导出单块 PDF（${res.page_count} 页）`, false, res.pdf_path)
    })

  const bindOrOpenSelected = (sel = selected.value) =>
    runOneNote(async () => {
      if (!sel) return
      const ref = sel.block_uid || sel.block_id
      const res = sel.binding
        ? await libraryApi.openOneNote(sel.book_key, ref)
        : await libraryApi.bindOneNote(sel.book_key, ref, topic.value || '')
      syncBindingRecord(sel.book_key, sel.block_uid, res)
      notify(sel.binding ? `已打开 OneNote 笔记：${sel.title}` : `已创建并打开 OneNote 笔记：${sel.title}`)
    })

  const unbindBlock = (bookKey: string, blockUid: string, blockRef = blockUid) =>
    runOneNote(async () => {
      const res = await libraryApi.unbindOneNote(bookKey, blockRef)
      syncBindingRecord(bookKey, blockUid, null)
      notify(
        res.retained_one_path
          ? `已解绑账本记录，原 .one 手写文件仍保留：${res.retained_one_path}`
          : '已解绑账本记录',
      )
    })

  return reactive({
    health,
    ocrStatus,
    subView,
    inspectorTab,
    query,
    topic,
    shelf,
    searching,
    searchError,
    currentBookDetail,
    loadingBook,
    bookError,
    bindings,
    loadingBindings,
    selected,
    previewPage,
    expertDetail,
    loadingExpert,
    basket,
    basketTitle,
    exportingBasket,
    lastExport,
    message,
    warning,
    fallbackPdfPath,
    busy,
    notify,
    refreshStatus,
    ensureLoaded,
    openBook,
    search,
    selectBlock,
    stepPreviewPage,
    inBasket,
    addToBasket,
    removeFromBasket,
    moveBasket,
    clearBasket,
    exportBasket,
    basketSummaryText,
    exportSelectedBlock,
    bindOrOpenSelected,
    unbindBlock,
  })
}

export function fromVirtualBlock(b: VirtualBlock, bookKey: string, bookTitle: string): BlockSelection {
  return {
    book_key: bookKey,
    book_title: bookTitle,
    block_id: b.block_id,
    block_uid: b.block_uid,
    title: b.title,
    printed_start: b.printed_start,
    printed_end: b.printed_end,
    page_count: b.page_count,
    toc_path: b.toc_path,
    binding: b.binding,
  }
}

export function fromMatchedBlock(b: MatchedBlock, bookKey: string, bookTitle: string): BlockSelection {
  return {
    book_key: bookKey,
    book_title: bookTitle,
    block_id: b.block_id,
    block_uid: b.block_uid,
    title: b.title,
    printed_start: b.printed_start,
    printed_end: b.printed_end,
    page_count: b.page_count,
    toc_path: b.toc_path,
    binding: b.binding,
  }
}

export function toBasketItem(sel: BlockSelection): BasketItem {
  return {
    book_key: sel.book_key,
    book_title: sel.book_title,
    block_id: sel.block_id,
    block_uid: sel.block_uid,
    title: sel.title,
    printed_start: sel.printed_start,
    printed_end: sel.printed_end,
    page_count: sel.page_count,
  }
}
