<script setup lang="ts">
import { computed } from 'vue'
import { useWorkbench, type View } from '../composables/workbench'

const app = useWorkbench()
const { books, library, mask, copy } = app

const title = computed(() => {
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
  { key: 'library', label: '③ 专题书库' },
]
</script>
<template>
  <header>
    <div class="header-title-wrap">
      <button
        id="copyBookBtn"
        :disabled="!books.active"
        title="一键复制当前书目完整名称"
        @click="copy(books.active, 'header:' + books.active)"
      >
        {{ books.copied === 'header:' + books.active ? '✓ 已复制' : '📋 复制书名' }}
      </button>
      <h2 id="pageTitle" :title="title">{{ title }}</h2>
    </div>
    <div id="viewTabs" class="view-tabs">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        :data-view="tab.key"
        :class="{ active: app.view === tab.key }"
        @click="app.switchView(tab.key)"
      >
        {{ tab.label }}
        <span v-if="tab.key === 'library' && library.basket.length" class="tab-count">
          {{ library.basket.length }}
        </span>
      </button>
    </div>
  </header>
</template>
