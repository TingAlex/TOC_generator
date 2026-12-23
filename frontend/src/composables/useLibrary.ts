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
  TocSearchHit,
  TocSearchResponse,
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

  const tocQuery = ref('')
  const tocBookFilter = ref('')
  const tocResults = ref<TocSearchResponse | null>(null)
  const tocSearching = ref(false)
  const tocSearchError = ref('')
  const activeTocHitKey = ref('')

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

  let resume: {selection: typeof selected.value; page:number; scroll:number} | undefined
  const resultScroll = ref(0)
  const studyFilter = ref('讲解优先')
  function rememberResults() {
    resume={selection:selected.value,page:previewPage.value,scroll:document.getElementById('tocSearchResults')?.scrollTop || 0}
  }
  function restoreResults() {
    if(!resume) return
    const prior=resume
    resume=undefined
    resultScroll.value=prior.scroll
    if(prior.selection) void selectBlock(prior.selection,prior.page)
    else selected.value=null
  }
  async function ensureLoaded(activeBook = '') {
    if (!loadedMeta) await refreshStatus()
    if (activeBook && currentBookDetail.value?.book_key !== activeBook) {
      await openBook(activeBook, false)
    }
  }

  let bookEpoch=0
  async function openBook(bookKey: string, switchTab = true, background=false) {
    const epoch=++bookEpoch
    if (!bookKey) return
    if (switchTab) subView.value = 'book'
    loadingBook.value = true
    bookError.value = ''
    try {
      const detail = await libraryApi.book(bookKey)
      if(epoch!==bookEpoch || (background && selected.value && selected.value.book_key!==bookKey))return
      currentBookDetail.value = detail
      if (!background && (!selected.value || (switchTab && selected.value.book_key !== detail.book_key)) && detail.blocks.length) {
        await selectBlock(fromVirtualBlock(detail.blocks[0], detail.book_key, detail.title))
      }
    } catch (e) {
      if(epoch!==bookEpoch)return
      bookError.value = e instanceof Error ? e.message : String(e)
      currentBookDetail.value = null
    } finally {
      if(epoch===bookEpoch) loadingBook.value = false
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

  async function selectBlock(sel: BlockSelection, initialPage = 1) {
    selected.value = sel
    previewPage.value = clamp(initialPage, 1, Math.max(1, sel.page_count))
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

  async function selectTocHit(hit: TocSearchHit) {
    activeTocHitKey.value = `${hit.book_key}:${hit.printed_page}:${hit.title}`
    if (!hit.has_source_pdf || !hit.block_id || !hit.block_uid) {
      notify('该书缺少源 PDF，暂无法预览原页', true)
      return
    }
    await selectBlock(fromTocHit(hit), hit.rel_page)
  }

  let searchId = 0
  function clearTocResults(){
    ++searchId
    tocSearching.value=false
    tocResults.value=null
    tocSearchError.value=''
    notify('输入知识点开始检索')
  }
  async function searchToc(nextQuery = tocQuery.value, nextBook = tocBookFilter.value) {
    const q = nextQuery.trim()
    tocQuery.value = q
    tocBookFilter.value = nextBook
    if (!q) {
      notify('请输入要搜索的目录关键词（如：三次韦达）', true)
      return
    }
    const id = ++searchId
    tocSearching.value = true
    tocSearchError.value = ''
    try {
      const result = await libraryApi.tocSearch(q, nextBook)
      if (id !== searchId) return
      resultScroll.value=0
      studyFilter.value="讲解优先"
      tocResults.value = result
      selected.value = null
      notify(`共找到 ${result.total} 条（已扫 ${result.book_count} 本书）`)
      const firstPreviewable = result.hits.find((h) => h.has_source_pdf && h.block_id && h.block_uid)
      if (firstPreviewable) {
        await selectTocHit(firstPreviewable)
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      if (id !== searchId) return
      tocSearchError.value = msg
      notify('知识检索失败：' + msg, true)
    } finally {
      if (id === searchId) tocSearching.value = false
    }
  }

  // A shared boundary page has two complementary masks in clean mode.
  // In original mode skip the duplicate physical page in either direction.
  function relativePage(delta:number, original=false) {
    const sel=selected.value
    if(!sel)return null
    const book=currentBookDetail.value
    let index=book?.book_key===sel.book_key ? book.blocks.findIndex(b=>b.block_uid===sel.block_uid) : -1
    let block=sel, page=previewPage.value
    const dir=Math.sign(delta)
    for(let i=0;i<Math.abs(delta);i++){
      const pdf=index>=0 ? book!.blocks[index]!.pdf_start+page-1 : -1
      page+=dir
      while(page<1 || page>block.page_count){
        if(!book || index<0)return null
        index+=dir
        const next=book.blocks[index]
        if(!next)return null
        block=fromVirtualBlock(next,book.book_key,book.title)
        page=dir>0 ? 1 : block.page_count
        if(original)page=dir>0 ? Math.max(page,pdf-next.pdf_start+2) : Math.min(page,pdf-next.pdf_start)
      }
    }
    return {block,page}
  }

  function stepPreviewPage(delta:number,original=false){
    let to=relativePage(delta,original)
    if(!to && Math.abs(delta)>1)to=relativePage(Math.sign(delta),original)
    if(!to)return
    if(to.block.block_uid===selected.value?.block_uid)previewPage.value=to.page
    else void selectBlock(to.block,to.page)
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
    if (tocResults.value) {
      tocResults.value = {
        ...tocResults.value,
        hits: tocResults.value.hits.map((h) =>
          h.book_key === bookKey && h.block_uid === blockUid ? { ...h, binding } : h,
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
      const page=sel.block_uid===selected.value?.block_uid?previewPage.value:1
      const res = sel.binding
        ? await libraryApi.openOneNote(sel.book_key, ref, page)
        : await libraryApi.bindOneNote(sel.book_key, ref, topic.value || '', page)
      syncBindingRecord(sel.book_key, sel.block_uid, res)
      notify(res.focused ? `已定位到 OneNote · 第 ${sel.printed_start+page-1} 页` : `已打开章节笔记 · ${sel.title}（未找到当前页定位）`)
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
    tocQuery,
    tocBookFilter,
    tocResults,
    tocSearching,
    tocSearchError,
    activeTocHitKey,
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
    clearTocResults, rememberResults, restoreResults, resultScroll, studyFilter,
    ensureLoaded,
    openBook,
    search,
    searchToc,
    selectTocHit,
    selectBlock,
    relativePage, stepPreviewPage,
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

export function fromTocHit(hit: TocSearchHit): BlockSelection {
  return {
    book_key: hit.book_key,
    book_title: hit.book_title,
    block_id: hit.block_id || '',
    block_uid: hit.block_uid || '',
    title: hit.block_title || hit.title,
    printed_start: hit.printed_start,
    printed_end: hit.printed_end,
    page_count: hit.page_count,
    toc_path: hit.toc_path,
    binding: hit.binding,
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
