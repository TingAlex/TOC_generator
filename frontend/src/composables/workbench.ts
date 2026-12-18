import { reactive, ref, inject, markRaw, type InjectionKey } from 'vue'
import { useBooks } from './useBooks'
import { useImageCache } from './useImageCache'
import { useLibrary } from './useLibrary'
import { useMaskEditor } from './useMaskEditor'
import { useSplitPlan } from './useSplitPlan'
import { api } from '../lib/api'
import type { StatusAction } from '../lib/types'

export type View = 'plan' | 'mask' | 'library'

export function createWorkbench() {
  const books = useBooks()
  const cache = markRaw(useImageCache())
  const library = useLibrary()
  const mask = useMaskEditor(books, (book) => plan.invalidate(book))
  const plan = useSplitPlan((r) => {
    books.update(r.book_summary)
    mask.load(r.book_detail, mask.index, true)
  })
  const view = ref<View>('mask')
  const busy = ref(false)

  function notify(text: string, w = false) {
    if (view.value === 'plan') plan.notify(text, w)
    else if (view.value === 'library') library.notify(text, w)
    else mask.notify(text, w)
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
    if (view.value === 'library') {
      await library.openBook(book, true)
    }
  }

  const init = () =>
    navigate(async () => {
      const first = await books.load()
      if (first) await open(first.book)
    })

  const choose = (book: string) => navigate(() => open(book))

  const switchView = (next: View) => {
    if (view.value === next || (!books.active && next !== 'library')) return
    return navigate(async () => {
      if (next === 'plan') await plan.load(books.active)
      if (next === 'library') await library.ensureLoaded(books.active)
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
    if (view.value === 'library') return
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
    const prev = () => mask.flipPage(mask.index - 1)
    const next = () => mask.flipPage(mask.index + 1)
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
    if (mask.dirty || mask.saving || plan.dirty || mask.dragging || busy.value) {
      e.preventDefault()
      e.returnValue = ''
    }
  }

  return reactive({
    books,
    library,
    mask,
    plan,
    cache,
    view,
    busy,
    navigate,
    init,
    choose,
    switchView,
    status,
    copy,
    adjacent,
    key,
    unload,
  })
}

export const workbenchKey: InjectionKey<ReturnType<typeof createWorkbench>> = Symbol('workbench')
export const useWorkbench = () => inject(workbenchKey)!
