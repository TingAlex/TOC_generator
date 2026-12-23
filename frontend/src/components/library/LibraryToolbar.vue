<script setup lang="ts">
import { useWorkbench } from '../../composables/workbench'

const app=useWorkbench()
const { library: lib, books } = app

const topics = [
  '全科综合',
  '圆锥曲线',
  '解析几何',
  '函数与导数',
  '立体几何',
  '三角函数与解三角形',
  '数列与不等式',
  '概率与统计',
  '平面向量与复数',
]

const quickQueries = ['定点定值', '齐次化', '极点极线', '隐零点', '外接球', '排列组合']

function pickQuick(term: string) {
  lib.query = term
  void lib.search(term, lib.topic)
}

function openCurrentBook() {
  if (books.active) void lib.openBook(books.active, true)
  else lib.subView = 'book'
}

async function openBindings() {
  lib.subView = 'bindings'
  await lib.refreshStatus()
}
</script>
<template>
  <div id="libraryToolbar">
    <button @click="app.switchView('toc-search')">← 返回{{ lib.tocResults ? '「'+lib.tocResults.query+'」搜索结果' : '知识检索' }}</button>
    <form class="lib-search-form" @submit.prevent="lib.search()">
      <input
        id="libSearchInput"
        v-model="lib.query"
        placeholder="输入专题或知识点，如：圆锥曲线 定点定值、隐零点、外接球…"
        aria-label="书库知识检索"
      />
      <select id="libTopicSelect" v-model="lib.topic" aria-label="专题过滤">
        <option value="">自动识别专题</option>
        <option v-for="t in topics" :key="t" :value="t">{{ t }}</option>
      </select>
      <button id="libSearchBtn" type="submit" class="active" :disabled="lib.searching">
        {{ lib.searching ? '检索中…' : '🔍 检索知识块' }}
      </button>
    </form>

    <div class="lib-quick-row">
      <div class="lib-chips">
        <button
          v-for="q in quickQueries"
          :key="q"
          type="button"
          class="chip-btn"
          :class="{ active: lib.query === q }"
          @click="pickQuick(q)"
        >
          {{ q }}
        </button>
      </div>
      <div class="lib-subtabs">
        <button
          type="button"
          data-subview="search"
          :class="{ active: lib.subView === 'search' }"
          @click="lib.subView = 'search'"
        >
          专题检索
        </button>
        <button
          type="button"
          data-subview="book"
          :class="{ active: lib.subView === 'book' }"
          @click="openCurrentBook"
        >
          当前书目块
        </button>
        <button
          type="button"
          data-subview="bindings"
          :class="{ active: lib.subView === 'bindings' }"
          @click="openBindings"
        >
          已绑笔记 ({{ lib.bindings.length }})
        </button>
      </div>
      <div class="lib-pills">
        <span
          v-if="lib.ocrStatus"
          class="status-pill"
          :class="{ live: lib.ocrStatus.running }"
          :title="`OCR 模型：${lib.ocrStatus.model}`"
        >
          OCR {{ lib.ocrStatus.done_pages }}/{{ lib.ocrStatus.total_pages }} 页
          {{ lib.ocrStatus.running ? '· 运行中' : '' }}
        </span>
        <span
          v-if="lib.health"
          class="status-pill"
          :class="{ live: lib.health.onenote_available, warn: !lib.health.onenote_available }"
        >
          {{ lib.health.onenote_available ? 'OneNote 就绪' : 'OneNote 离线(可导PDF)' }}
        </span>
      </div>
    </div>
  </div>
</template>
