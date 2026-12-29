<script setup lang="ts">
import Walkthrough from "./components/Walkthrough.vue"
import { onMounted, onUnmounted, provide } from 'vue'
import { createWorkbench, workbenchKey } from './composables/workbench'
import SidebarBooks from './components/SidebarBooks.vue'
import HeaderBar from './components/HeaderBar.vue'
import PlanView from './components/plan/PlanView.vue'
import MaskView from './components/mask/MaskView.vue'
import HomeView from './components/HomeView.vue'
import ChunkReviewView from './components/library/ChunkReviewView.vue'
import LibraryView from './components/library/LibraryView.vue'
import TocSearchView from './components/library/TocSearchView.vue'
import AdjacentModal from './components/modals/AdjacentModal.vue'
import ShortcutHelpModal from './components/modals/ShortcutHelpModal.vue'
import SyncLibraryModal from './components/modals/SyncLibraryModal.vue'
import ScanStartsModal from './components/modals/ScanStartsModal.vue'

import { api } from './lib/api'
import { libraryApi } from './lib/libraryApi'
const STUDY_ITEM_PREFIX = 'tocgen.study.item.v1.'
const STUDY_MIGRATED_KEY = 'tocgen.study.migrated_8791_v1'

async function migrateLocalStudyItems() {
  if (localStorage.getItem(STUDY_MIGRATED_KEY)) return
  const items: unknown[] = []
  for (let i = 0; i < localStorage.length; i++) {
    const key = localStorage.key(i)
    if (!key?.startsWith(STUDY_ITEM_PREFIX)) continue
    try {
      const parsed = JSON.parse(localStorage.getItem(key)!)
      if (parsed?.parts?.length && parsed.id === key.slice(STUDY_ITEM_PREFIX.length)) {
        items.push(parsed)
      }
    } catch {
      /* Preserve unreadable local records untouched. */
    }
  }
  if (!items.length) {
    localStorage.setItem(STUDY_MIGRATED_KEY, 'empty')
    return
  }
  try {
    await libraryApi.publishStudy(items)
    localStorage.setItem(STUDY_MIGRATED_KEY, new Date().toISOString())
  } catch {
    /* 8791 may be offline; retry automatically on next visit without deleting localStorage backup. */
  }
}
const app = createWorkbench()
async function reviewStarts(){
  const book=app.books.active
  try{
    const detail=await api.reviewStarts(book)
    if(book!==app.books.active)return
    app.mask.load(detail)
    app.books.update({book,status:detail.status,pages:detail.pages.length,confirmed:app.mask.confirmed,noted:0,new_pages:0,has_plan:!!app.books.list.find(b=>b.book===book)?.has_plan})
    if(!detail.pages.length)app.mask.notify('目录没有第二个章节起点，请先调整目录规划',true)
  }catch(e){app.mask.notify(String(e),true)}
}
provide(workbenchKey, app)

function dismiss(e: MouseEvent) {
  if (e.target instanceof Element && !e.target.closest('#shortcutHelp,#helpToggle'))
    app.mask.help = false
}

onMounted(() => {
  document.addEventListener('keydown', app.key)
  document.addEventListener('click', dismiss)
  window.addEventListener('beforeunload', app.unload)
  const params = new URLSearchParams(location.search)
  const hasStudyLink = params.has('clip') || (params.has('book') && params.has('block'))
  const isEngineering = params.has('engineering') || params.has('walk') || params.has('stay')
  const isLiveLibraryPort = ['8771', '8766'].includes(location.port)
  if (isLiveLibraryPort) {
    void migrateLocalStudyItems()
    if (hasStudyLink && !isEngineering) {
      const target = `${location.protocol}//${location.hostname || '127.0.0.1'}:8790/#/books?${params.toString()}`
      location.replace(target)
      return
    }
  }
  void app.init()
  if (hasStudyLink) void app.switchView('toc-search')
})

onUnmounted(() => {
  document.removeEventListener('keydown', app.key)
  document.removeEventListener('click', dismiss)
  window.removeEventListener('beforeunload', app.unload)
})
</script>
<template>
  <SidebarBooks v-if="app.view !== 'home' && app.view !== 'toc-search' && !(app.view==='library' && app.library.subView==='book')" />
  <main :class="{ 'is-home': app.view === 'home' }" :inert="app.busy">
    <HeaderBar />
    <HomeView v-if="app.view === 'home'" />
    <PlanView v-else-if="app.view === 'plan'" />
    <LibraryView v-else-if="app.view === 'library' && app.library.subView!=='book'" />
    <TocSearchView v-else-if="app.view === 'toc-search' || app.view==='library'" />
    <ChunkReviewView v-else-if="app.view === 'chunks'" />
    <MaskView v-else />
  </main>
  <Teleport to="body">
    <Walkthrough />
    <div id="empty" v-if="!app.busy && app.view === 'mask' && !app.mask.page">
      {{
        app.books.active
          ? '暂无已标记的共享页。如需逐节检查，可加载全部章节起始页。'
          : '没有可审核的边界页'
      }}
      <button style="pointer-events:auto" v-if="app.books.active && app.mask.unsplitPages.length" @click="app.openScan()">🔍 漏拆快扫 ({{ app.mask.unsplitPages.length }})</button>
      <button style="pointer-events:auto" v-if="app.books.active" @click="reviewStarts">检查全部章节起点</button>
    </div>
    <ShortcutHelpModal v-if="app.mask.help" />
    <AdjacentModal v-if="app.mask.adjacent" />
    <SyncLibraryModal v-if="app.syncOpen" />
    <ScanStartsModal v-if="app.scanOpen" />
  </Teleport>
</template>
