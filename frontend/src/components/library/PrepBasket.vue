<script setup lang="ts">
import { computed } from 'vue'
import { useWorkbench } from '../../composables/workbench'

const { library: lib, copy } = useWorkbench()

const totalPages = computed(() => lib.basket.reduce((acc, x) => acc + x.page_count, 0))
</script>
<template>
  <div id="prepBasket" class="inspector-body">
    <div class="basket-header">
      <input
        id="basketTitleInput"
        v-model="lib.basketTitle"
        placeholder="备课讲义标题…"
        aria-label="备课讲义标题"
      />
      <span class="basket-summary">{{ lib.basket.length }} 块 · {{ totalPages }} 页</span>
    </div>

    <div v-if="!lib.basket.length" class="lib-empty-hint">
      备课篮为空。在左侧检索结果或书目块列表点击「+ 备课篮」，即可跨书挑选知识块、调整授课顺序并一键合并导出讲义 PDF。
    </div>

    <div v-else class="basket-list">
      <div v-for="(item, idx) in lib.basket" :key="item.block_uid + '@' + item.book_key" class="basket-item">
        <span class="basket-order">{{ String(idx + 1).padStart(2, '0') }}</span>
        <div class="basket-info">
          <div class="basket-title">{{ item.title }}</div>
          <div class="basket-meta">{{ item.book_title }} · [{{ item.block_id }}] · {{ item.page_count }}页</div>
        </div>
        <div class="basket-controls">
          <button type="button" :disabled="idx === 0" title="上移" @click="lib.moveBasket(idx, -1)">↑</button>
          <button type="button" :disabled="idx === lib.basket.length - 1" title="下移" @click="lib.moveBasket(idx, 1)">↓</button>
          <button type="button" title="移除" @click="lib.removeFromBasket(item.book_key, item.block_uid)">×</button>
        </div>
      </div>
    </div>

    <div v-if="lib.lastExport" class="basket-export-box">
      <div>✓ 已生成：<strong>{{ lib.lastExport.filename }}</strong>（{{ lib.lastExport.total_pages }} 页）</div>
      <div class="basket-path" :title="lib.lastExport.pdf_path">{{ lib.lastExport.pdf_path }}</div>
      <a class="download-link" :href="lib.lastExport.download_url" :download="lib.lastExport.filename">
        ⬇ 下载合并讲义 PDF
      </a>
    </div>

    <div class="basket-footer-actions">
      <button
        id="exportBasketBtn"
        type="button"
        class="active"
        :disabled="!lib.basket.length || lib.exportingBasket"
        @click="lib.exportBasket()"
      >
        {{ lib.exportingBasket ? '合并生成中…' : '合并导出讲义 PDF' }}
      </button>
      <button
        type="button"
        :disabled="!lib.basket.length"
        @click="copy(lib.basketSummaryText(), 'basket-md')"
      >
        复制备课清单
      </button>
      <button type="button" :disabled="!lib.basket.length" @click="lib.clearBasket()">清空</button>
    </div>
  </div>
</template>
