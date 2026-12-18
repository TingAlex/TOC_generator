<script setup lang="ts">
import { useWorkbench } from '../../composables/workbench'

const { library: lib } = useWorkbench()

function openFromBinding(b: (typeof lib.bindings)[number]) {
  void lib.bindOrOpenSelected({
    book_key: b.book_key,
    book_title: b.book_title || b.book_key,
    block_id: b.block_id,
    block_uid: b.block_uid || '',
    title: b.title,
    printed_start: b.printed_start ?? 1,
    printed_end: (b.printed_start ?? 1) + Math.max(0, b.page_count - 1),
    page_count: b.page_count,
    toc_path: b.toc_path ?? [],
    binding: b,
  })
}
</script>
<template>
  <div id="bindingsPane" class="lib-scroll">
    <div v-if="!lib.bindings.length" class="lib-empty-hint">
      暂无已绑定的 OneNote 知识块。检索专题或在「当前书目块」中点击 OneNote 即可按需生成独立手写分区（不会覆盖历史笔记）。
    </div>
    <div v-for="b in lib.bindings" :key="(b.block_uid || b.block_id) + '@' + b.book_key" class="shelf-book">
      <div class="shelf-book-head">
        <span class="block-id">{{ b.block_id }}</span>
        <strong class="shelf-book-title">{{ b.book_title || b.book_key }} · {{ b.title }}</strong>
        <span class="block-pages">{{ b.page_count }} 页</span>
      </div>
      <div class="binding-meta">
        <span>专题：{{ b.topic || '未分类' }}</span>
        <span v-if="b.block_uid" class="uid-chip">{{ b.block_uid }}</span>
      </div>
      <div class="binding-actions">
        <button type="button" class="mini-btn" @click="lib.openBook(b.book_key, true)">查看所属书</button>
        <button type="button" class="mini-btn active" :disabled="lib.busy" @click="openFromBinding(b)">
          打开 OneNote
        </button>
        <button
          type="button"
          class="mini-btn"
          :disabled="lib.busy"
          @click="lib.unbindBlock(b.book_key, b.block_uid || '', b.block_uid || b.block_id)"
        >
          解绑（保留手写）
        </button>
      </div>
    </div>
  </div>
</template>
