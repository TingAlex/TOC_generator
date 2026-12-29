<script setup lang="ts">
import {hubUrl} from "../lib/hubUrl"
import { computed } from 'vue'
import { useWorkbench, type View } from '../composables/workbench'

const app = useWorkbench()
const { books, library, mask, copy } = app

const returnToMainReaderUrl = computed(() => {
  if (typeof window === 'undefined') return hubUrl('/books').href
  const params = new URLSearchParams(window.location.search)
  const book = (app.view === 'chunks' && app.chunks.bookKey) ? app.chunks.bookKey : (params.get('book') || books.active || '')
  const block = (app.view === 'chunks' && app.chunks.blockId) ? app.chunks.blockId : (params.get('block') || app.chunks.blockId || '')
  const relPage = (app.view === 'chunks' && app.chunks.currentPage) ? String(app.chunks.currentPage) : (params.get('rel_page') || '')
  const out = new URLSearchParams()
  if (book) out.set('book', book)
  if (block) out.set('block', block)
  if (relPage) out.set('page', relPage)
  const base = hubUrl('/books').href
  return out.toString() ? `${base}?${out.toString()}` : base
})

const copyKey = computed(()=>app.view==='toc-search' || app.view==='library'
  ? library.selected?.book_key || library.tocBookFilter || '' : books.active)
const title = computed(() => {
  if (app.view === 'home') return '教辅处理与知识库工作台 · 请选择功能区'
  if (app.view === 'chunks') return (app.chunks.bookKey || books.active || '全库') + ' · OCR框修整与配对'
  if (app.view === 'toc-search') return '知识检索 · 原页阅读'
  if (app.view === 'library') return '专题书库 · 备课工作台'
  if (app.view === 'plan') return books.active + ' · 目录规划'
  const p = mask.page
  return p
    ? `PDF p${p.pdf_page} / 印刷 p${p.printed_page} · ${p.sections.join(' → ')}`
    : books.active || '选择一本书开始审核'
})

const tabs: { key: View; label: string }[] = [
  { key: 'plan', label: '① 目录规划' },
  { key: 'mask', label: '② 边界遮罩' },
  { key: 'toc-search', label: '③ 教辅知识库' },
  { key: 'chunks', label: '④ OCR框修整与配对' },
]
</script>
<template>
  <header>
    <div class="header-title-wrap">
      <button
        id="homeBtn"
        data-view="home"
        :class="{ active: app.view === 'home' }"
        title="返回功能选择首页"
        @click="app.switchView('home')"
      >
        🏠 首页
      </button>
      <a
        :href="returnToMainReaderUrl"
        style="display:inline-flex;align-items:center;padding:4px 10px;border-radius:6px;background:#2563eb;color:#fff;text-decoration:none;font-size:12px;font-weight:600;white-space:nowrap"
        title="返回 8790 统一教辅研习室对应书页"
      >
        📚 回教辅阅读 (8790)
      </a>
      <button
        v-if="app.view !== 'home'"
        id="copyBookBtn"
        :disabled="!copyKey"
        title="一键复制当前书目完整名称"
        @click="copy(copyKey, 'header:' + copyKey)"
      >
        {{ books.copied === 'header:' + copyKey ? '✓ 已复制' : '📋 复制书名' }}
      </button>
      <h2 id="pageTitle" :title="title">{{ title }}</h2>
    </div>
    <button
      id="syncLibraryBtn"
      type="button"
      class="sync-lib-btn"
      :disabled="app.busy || app.syncBusy"
      title="比对差异并将变更章节 PDF 增量写回 OneDrive 教辅库"
      @click="app.openSync()"
    >
      ⬆ 同步 OneDrive
    </button>
    <div id="viewTabs" class="view-tabs">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        :data-view="tab.key"
        :class="{ active: app.view === tab.key || (app.view==='library' && tab.key==='toc-search') }"
        @click="app.switchView(tab.key)"
      >
        {{ tab.label }}
        <span v-if="tab.key === 'toc-search' && library.basket.length" class="tab-count">
          {{ library.basket.length }}
        </span>
      </button>
    </div>
  </header>
</template>
