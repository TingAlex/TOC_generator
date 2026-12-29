import { reactive, ref, inject, markRaw, type InjectionKey } from 'vue'
import { useBooks } from './useBooks'
import { useChunkReview } from './useChunkReview'
import { useImageCache } from './useImageCache'
import { useLibrary } from './useLibrary'
import { useMaskEditor } from './useMaskEditor'
import { useSplitPlan } from './useSplitPlan'
import { api } from '../lib/api'
import type { StatusAction } from '../lib/types'

export type View = 'home' | 'plan' | 'mask' | 'library' | 'toc-search' | 'chunks'

export function createWorkbench() {
  const books = useBooks()
  const cache = markRaw(useImageCache())
  const library = useLibrary()
  const chunks = useChunkReview()
  const mask = useMaskEditor(books, (book) => plan.invalidate(book))
  const plan = useSplitPlan((r) => {
    books.update(r.book_summary)
    mask.load(r.book_detail, mask.index, true)
  })
  const view = ref<View>('home')
  const busy = ref(false)
  const syncOpen = ref(false)
  const syncBusy = ref(false)
  const scanOpen = ref(false)

  function notify(text: string, w = false) {
    if (view.value === 'plan') plan.notify(text, w)
    else if (view.value === 'chunks') chunks.notify(text, w)
    else if (view.value === 'library' || view.value === 'toc-search') library.notify(text, w)
    else if (view.value === 'mask') mask.notify(text, w)
  }

  async function navigate(action: () => void | Promise<void>) {
    if (busy.value || mask.dragging || plan.dragging) return
    busy.value = true
    try {
      await mask.flush()
      await plan.flush()
      await action()
    } catch (e) {
      if (!plan.dirty) notify(String(e), true)
    } finally {
      busy.value = false
    }
  }

  async function open(book: string, n = 0) {
    const detail = await api.book(book)
    if (view.value === 'plan') await plan.load(book)
    mask.load(detail, n)
    const pages = detail.pages
    books.update({
      book,
      status: detail.status,
      pages: pages.length,
      confirmed: mask.confirmed,
      noted: pages.filter((p) => p.note).length,
      new_pages: pages.filter((p) => p.is_new).length,
      has_plan: books.list.find((b) => b.book === book)?.has_plan ?? false,
    })
    if (view.value === 'toc-search') {
      library.rememberResults()
      view.value='library'
      await library.openBook(book,true)
    } else if (view.value === 'library') {
      await library.openBook(book, true)
    } else if (view.value === 'chunks') {
      await chunks.loadBook(book, false)
    }
  }

  let ready:Promise<void> = Promise.resolve()
  const init = () => {
    ready=(async()=>{
      const first=await books.load()
      if (!first) return
      const params=new URLSearchParams(location.search)
      const data=await api.book(first.book)
      const targetPdf=Number(params.get('pdf_page') || 0)
      const targetPrinted=Number(params.get('page') || 0)
      let i=-1
      if (targetPdf > 0 && data.pages.length) {
        i = data.pages.findIndex(p => p.pdf_page === targetPdf)
        if (i < 0) {
          let bestDist = Infinity
          data.pages.forEach((p, idx) => {
            const d = Math.abs(p.pdf_page - targetPdf)
            if (d < bestDist) { bestDist = d; i = idx }
          })
        }
      } else if (targetPrinted > 0) {
        i = data.pages.findIndex(p => p.printed_page === targetPrinted)
      }
      if (!books.active) mask.load(data, Math.max(i, 0))
      const reqView = params.get('view')
      if (reqView === 'mask' || (params.get('review') === '1' && view.value === 'home')) {
        view.value = 'mask'
      } else if (reqView === 'plan') {
        await plan.load(first.book)
        view.value = 'plan'
      } else if (reqView === 'chunks') {
        await chunks.loadBook(first.book, false)
        const reqBlock = params.get('block')
        if (reqBlock) await chunks.loadScene(first.book, reqBlock)
        const relP = Number(params.get('rel_page') || 0)
        if (relP >= 1) chunks.currentPage = relP
        view.value = 'chunks'
      }
    })().catch(e=>notify(String(e),true))
    return ready
  }

  const choose = (book: string) => navigate(() => open(book))

  const switchView = (next: View): Promise<void> | undefined => {
    if (view.value === next) return
    if (!books.active && (next === 'plan' || next === 'mask' || next === 'chunks')) {
      return ready.then(()=>books.active ? switchView(next) : undefined)
    }
    return navigate(async () => {
      if (next === 'plan') await plan.load(books.active)
      if (next === 'library' || next === 'toc-search') void library.ensureLoaded()
      if (view.value==='toc-search') library.rememberResults()
      if (next==='toc-search') library.restoreResults()
      if (next === 'chunks') await chunks.ensureLoaded(books.active)
      mask.help = mask.adjacent = false
      view.value = next
    })
  }

  const status = (action: StatusAction) =>
    navigate(async () => {
      const current = books.active
      const next = await books.status(action)
      if (next) await open(next, next === current ? mask.index : 0)
      if (action === 'archive' || action === 'unarchive')
        notify(action === 'archive' ? '已标为归档（不拆）' : '已取消归档')
    })

  const copy = async (text: string, key: string) => {
    const result = await books.copy(text, key)
    notify(result, result.startsWith('复制失败'))
  }

  const openSync = () =>
    navigate(() => {
      mask.help = mask.adjacent = false
      scanOpen.value = false
      syncOpen.value = true
    })

  const openScan = () =>
    navigate(() => {
      mask.help = mask.adjacent = false
      syncOpen.value = false
      scanOpen.value = true
    })

  function adjacent() {
    if (mask.adjacent) mask.adjacent = false
    else if (mask.page) return navigate(() => { mask.adjacent = true })
  }

  function key(e: KeyboardEvent) {
    if (
      e.defaultPrevented ||
      e.isComposing ||
      busy.value ||
      (e.target instanceof Element && e.target.closest('input,textarea,select,[contenteditable=true]'))
    )
      return
    if (syncOpen.value) {
      if (e.key.toLowerCase() === 'escape' && !syncBusy.value) {
        e.preventDefault()
        syncOpen.value = false
      }
      return
    }
    if (scanOpen.value) {
      if (e.key.toLowerCase() === 'escape') {
        e.preventDefault()
        scanOpen.value = false
      }
      return
    }
    if (view.value === 'home' || view.value === 'library' || view.value === 'toc-search') return
    if (view.value === 'chunks') return chunks.key(e)
    if (view.value === 'plan') return plan.key(e)
    const k = e.key.toLowerCase()
    if (k === 'escape') {
      mask.adjacent = mask.help = false
      mask.toggle('')
      return
    }
    if (mask.dragging) return
    if ((e.ctrlKey || e.metaKey) && k === 'z' && !mask.adjacent) {
      e.preventDefault()
      mask.undo(e.shiftKey)
      return
    }
    if (e.ctrlKey || e.metaKey || e.altKey) return
    if (k === 'p') {
      e.preventDefault()
      adjacent()
      return
    }
    if (mask.adjacent) return
    if (k === '?') {
      mask.help = !mask.help
      return
    }
    if (k === 'n' && books.active) {
      void navigate(mask.nextUnconfirmed)
      return
    }
    if (!mask.page) return
    const prev = () => mask.step(-1)
    const next = () => mask.step(1)
    const actions: Record<string, () => void> = {
      enter: mask.advance,
      ' ': mask.advance,
      a: prev,
      arrowleft: prev,
      d: next,
      arrowright: next,
      z: () => mask.whole(true),
      x: () => mask.whole(false),
      r: () => navigate(mask.reset),
      f: () => mask.toggle('frame'),
      b: () => mask.toggle('patch'),
      delete: () => mask.remove(),
      backspace: () => mask.remove(),
    }
    if (Object.hasOwn(actions, k)) {
      e.preventDefault()
      actions[k]()
    }
  }

  function unload(e: BeforeUnloadEvent) {
    if (mask.dirty || mask.saving || plan.dirty || mask.dragging || busy.value || syncBusy.value) {
      e.preventDefault()
      e.returnValue = ''
    }
  }

  return reactive({
    books,
    library,
    chunks,
    mask,
    plan,
    cache,
    view,
    busy,
    syncOpen,
    syncBusy,
    scanOpen,
    navigate,
    init,
    choose,
    switchView,
    status,
    copy,
    openSync,
    openScan,
    adjacent,
    key,
    unload,
  })
}

export const workbenchKey: InjectionKey<ReturnType<typeof createWorkbench>> = Symbol('workbench')
export const useWorkbench = () => inject(workbenchKey)!
