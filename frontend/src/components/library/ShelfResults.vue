<script setup lang="ts">
import { useWorkbench } from '../../composables/workbench'
import { fromMatchedBlock, toBasketItem } from '../../composables/useLibrary'

const { library: lib } = useWorkbench()

function stars(level: number) {
  return '★'.repeat(Math.max(1, Math.min(5, level))) + '☆'.repeat(Math.max(0, 5 - level))
}
</script>
<template>
  <div id="shelfResults" class="lib-scroll">
    <div v-if="!lib.shelf && !lib.searching" class="lib-empty-hint">
      输入核心知识点开始检索（如「定点定值」「极点极线」「隐零点」），系统会按「基础概念 → 知识框架 → 通法逻辑 → 同步刷题 → 专题拔高」自动排序推荐教辅与章节。
    </div>

    <div v-else-if="lib.searchError" class="lib-error-box">{{ lib.searchError }}</div>

    <template v-else-if="lib.shelf">
      <div class="shelf-summary-bar">
        <span>共命中 <strong>{{ lib.shelf.books.length }}</strong> 本教辅</span>
        <span v-if="lib.shelf.detected_topics.length" class="tag-list">
          专题：<em v-for="t in lib.shelf.detected_topics" :key="t" class="tag">{{ t }}</em>
        </span>
        <span v-if="lib.shelf.focus_terms.length" class="tag-list">
          扩展词：<em v-for="t in lib.shelf.focus_terms.slice(0, 10)" :key="t" class="tag muted">{{ t }}</em>
        </span>
      </div>

      <div v-if="!lib.shelf.books.length" class="lib-empty-hint">
        未找到匹配「{{ lib.shelf.query }}」的教辅或知识块，可以换个关键词或清空专题过滤试试。
      </div>

      <div v-for="book in lib.shelf.books" :key="book.book_key" class="shelf-book">
        <div class="shelf-book-head">
          <span class="stage-pill">{{ book.stage_label }}</span>
          <strong class="shelf-book-title">{{ book.title }}</strong>
          <span class="difficulty-stars" :title="`难度 ${book.profile.difficulty}/5`">
            {{ stars(book.profile.difficulty) }}
          </span>
          <button
            type="button"
            class="mini-btn"
            @click="lib.openBook(book.book_key, true)"
          >
            全书目录 →
          </button>
        </div>
        <div class="shelf-reason">{{ book.reason }}</div>

        <div class="matched-blocks">
          <div
            v-for="mb in book.matched_blocks"
            :key="mb.block_uid"
            class="block-row"
            :class="{
              active: lib.selected?.book_key === book.book_key && lib.selected?.block_uid === mb.block_uid,
            }"
            @click="lib.selectBlock(fromMatchedBlock(mb, book.book_key, book.title))"
          >
            <div class="block-row-main">
              <div class="block-title-line">
                <span class="block-id">{{ mb.block_id }}</span>
                <span class="block-title">{{ mb.title }}</span>
                <span class="block-pages">p{{ mb.printed_start }}–{{ mb.printed_end }} · {{ mb.page_count }}页</span>
              </div>
              <div class="block-badges">
                <span v-for="term in mb.matched_terms.slice(0, 4)" :key="term" class="badge-term">{{ term }}</span>
                <span v-if="mb.has_expert_card" class="badge-expert">专家卡</span>
                <span v-if="mb.ocr_done_pages" class="badge-ocr">OCR {{ mb.ocr_done_pages }}p</span>
                <span v-if="mb.qa_count" class="badge-qa">题答 {{ mb.qa_count }}</span>
                <span v-if="mb.binding" class="badge-onenote">OneNote 已绑</span>
              </div>
            </div>
            <div class="block-row-actions" @click.stop>
              <button
                type="button"
                class="mini-btn"
                :class="{ active: lib.inBasket(book.book_key, mb.block_uid) }"
                @click="
                  lib.inBasket(book.book_key, mb.block_uid)
                    ? lib.removeFromBasket(book.book_key, mb.block_uid)
                    : lib.addToBasket(toBasketItem(fromMatchedBlock(mb, book.book_key, book.title)))
                "
              >
                {{ lib.inBasket(book.book_key, mb.block_uid) ? '✓ 在篮中' : '+ 备课篮' }}
              </button>
              <button
                type="button"
                class="mini-btn"
                :disabled="lib.busy"
                @click="lib.bindOrOpenSelected(fromMatchedBlock(mb, book.book_key, book.title))"
              >
                {{ mb.binding ? '打开笔记' : 'OneNote' }}
              </button>
            </div>
          </div>
        </div>
      </div>

      <div v-if="lib.shelf.unavailable_books.length" class="unavailable-box">
        以下书籍源 PDF 暂不可用（已自动跳过）：
        <span v-for="u in lib.shelf.unavailable_books" :key="u.book_key" class="tag muted">
          {{ u.book_key }}（{{ u.error }}）
        </span>
      </div>
    </template>
  </div>
</template>
