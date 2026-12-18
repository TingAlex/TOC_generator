<script setup lang="ts">
import { computed, ref } from 'vue'
import { libraryApi } from '../../lib/libraryApi'
import { useWorkbench } from '../../composables/workbench'
import { toBasketItem } from '../../composables/useLibrary'
import PrepBasket from './PrepBasket.vue'

const { library: lib } = useWorkbench()
const showOcrText = ref(false)

const previewUrl = computed(() => {
  const sel = lib.selected
  if (!sel) return ''
  return libraryApi.blockPageUrl(sel.book_key, sel.block_uid || sel.block_id, lib.previewPage, 120)
})

const inBasketNow = computed(() =>
  lib.selected ? lib.inBasket(lib.selected.book_key, lib.selected.block_uid) : false,
)
</script>
<template>
  <aside id="libraryInspector">
    <div class="inspector-tabs">
      <button
        type="button"
        data-inspector="detail"
        :class="{ active: lib.inspectorTab === 'detail' }"
        @click="lib.inspectorTab = 'detail'"
      >
        块预览与专家卡
      </button>
      <button
        type="button"
        data-inspector="basket"
        :class="{ active: lib.inspectorTab === 'basket' }"
        @click="lib.inspectorTab = 'basket'"
      >
        备课篮 ({{ lib.basket.length }})
      </button>
    </div>

    <PrepBasket v-if="lib.inspectorTab === 'basket'" />

    <div v-else class="inspector-body">
      <div v-if="!lib.selected" class="lib-empty-hint">
        点击左侧任意知识块即可在此预览真实遮罩后页面、专家知识点归纳，或导出/绑定到 OneNote。
      </div>
      <template v-else>
        <div class="inspector-head">
          <div class="inspector-title">
            <strong>[{{ lib.selected.block_id }}] {{ lib.selected.title }}</strong>
            <span class="uid-chip" :title="lib.selected.block_uid">{{ lib.selected.block_uid }}</span>
          </div>
          <div class="inspector-sub">
            {{ lib.selected.book_title }} · 印刷 p{{ lib.selected.printed_start }}–{{ lib.selected.printed_end }}
            （共 {{ lib.selected.page_count }} 页）
          </div>
          <div class="inspector-actions">
            <button
              type="button"
              class="mini-btn"
              :class="{ active: inBasketNow }"
              @click="
                inBasketNow
                  ? lib.removeFromBasket(lib.selected.book_key, lib.selected.block_uid)
                  : lib.addToBasket(toBasketItem(lib.selected))
              "
            >
              {{ inBasketNow ? '✓ 移出备课篮' : '+ 加入备课篮' }}
            </button>
            <button type="button" class="mini-btn" :disabled="lib.busy" @click="lib.exportSelectedBlock()">
              导出单块 PDF
            </button>
            <button
              type="button"
              class="mini-btn active"
              :disabled="lib.busy"
              @click="lib.bindOrOpenSelected()"
            >
              {{ lib.selected.binding ? '打开 OneNote' : '绑定并打开 OneNote' }}
            </button>
            <button
              v-if="lib.selected.binding"
              type="button"
              class="mini-btn"
              :disabled="lib.busy"
              @click="lib.unbindBlock(lib.selected.book_key, lib.selected.block_uid)"
            >
              解绑
            </button>
          </div>
        </div>

        <div class="block-preview-bar">
          <button type="button" :disabled="lib.previewPage <= 1" @click="lib.stepPreviewPage(-1)">◀</button>
          <span>块内第 {{ lib.previewPage }} / {{ lib.selected.page_count }} 页</span>
          <button
            type="button"
            :disabled="lib.previewPage >= lib.selected.page_count"
            @click="lib.stepPreviewPage(1)"
          >
            ▶
          </button>
        </div>

        <div class="block-preview-frame">
          <img
            v-if="previewUrl"
            id="libBlockPreviewImg"
            :src="previewUrl"
            :alt="`${lib.selected.title} 第 ${lib.previewPage} 页`"
          />
        </div>

        <div v-if="lib.loadingExpert" class="expert-card muted-text">正在加载专家知识卡与题答关联…</div>
        <div v-else-if="lib.expertDetail?.card" class="expert-card">
          <div class="expert-card-title">
            <strong>专家精炼卡片</strong>
            <span class="badge-expert">{{ lib.expertDetail.card.topic }}</span>
          </div>
          <p v-if="lib.expertDetail.card.summary" class="expert-summary">{{ lib.expertDetail.card.summary }}</p>
          <div v-if="lib.expertDetail.card.core_concepts.length" class="expert-tags">
            <span>核心概念：</span>
            <em v-for="c in lib.expertDetail.card.core_concepts" :key="c" class="tag">{{ c }}</em>
          </div>
          <div v-if="lib.expertDetail.card.methods.length" class="expert-tags">
            <span>常用通法：</span>
            <em v-for="m in lib.expertDetail.card.methods" :key="m" class="tag muted">{{ m }}</em>
          </div>
          <div v-if="lib.expertDetail.card.pitfall_notes" class="expert-pitfall">
            易错提醒：{{ lib.expertDetail.card.pitfall_notes }}
          </div>
        </div>

        <div v-if="lib.expertDetail?.qa_links.length" class="expert-card">
          <strong>配套答案定位（{{ lib.expertDetail.qa_links.length }} 条）</strong>
          <div v-for="(qa, idx) in lib.expertDetail.qa_links.slice(0, 6)" :key="idx" class="qa-row">
            <span>{{ qa.q_label || '题' }} (p{{ qa.q_page }}) → {{ qa.ans_book_title }} p{{ qa.ans_page }}</span>
          </div>
        </div>

        <div v-if="lib.expertDetail?.ocr" class="expert-card">
          <button type="button" class="mini-btn" @click="showOcrText = !showOcrText">
            {{ showOcrText ? '收起 OCR 文本' : `查看 OCR 识别文本 (${lib.expertDetail.ocr.done_pages} 页)` }}
          </button>
          <pre v-if="showOcrText" class="ocr-text">{{ lib.expertDetail.ocr.md_text }}</pre>
        </div>
      </template>
    </div>
  </aside>
</template>
