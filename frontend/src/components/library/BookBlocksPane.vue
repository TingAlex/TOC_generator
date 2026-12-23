<script setup lang="ts">
import { ref, watchPostEffect } from 'vue'
import { useWorkbench } from '../../composables/workbench'
import { fromVirtualBlock, toBasketItem } from '../../composables/useLibrary'

const { library: lib } = useWorkbench()
const emit=defineEmits<{picked:[]}>()
const pane=ref<HTMLElement>()
watchPostEffect(()=>{
  const el=pane.value
  if(!el || lib.loadingBook || !lib.currentBookDetail || !lib.selected?.block_uid)return
  const row=el.querySelector<HTMLElement>('.block-row.active')
  if(row)el.scrollTop+=row.getBoundingClientRect().top-el.getBoundingClientRect().top-8
})
</script>
<template>
  <div id="bookBlocksPane" ref="pane" class="lib-scroll">
    <div v-if="lib.loadingBook" class="lib-empty-hint">正在读取全书虚拟块目录…</div>
    <div v-else-if="lib.bookError" class="lib-error-box">{{ lib.bookError }}</div>
    <div v-else-if="!lib.currentBookDetail" class="lib-empty-hint">请在左侧书单选择一本书查看其知识块。</div>
    <template v-else>
      <div class="book-profile-card">
        <div class="book-profile-head">
          <strong>{{ lib.currentBookDetail.title }}</strong>
          <span class="tag">{{ lib.currentBookDetail.profile.role }}</span>
          <span v-for="t in lib.currentBookDetail.profile.topics" :key="t" class="tag muted">{{ t }}</span>
        </div>
        <div class="shelf-reason">{{ lib.currentBookDetail.profile.summary }}</div>
      </div>

      <div v-if="lib.currentBookDetail.detached_bindings.length" class="detached-warn">
        <strong>⚠ 检测到 {{ lib.currentBookDetail.detached_bindings.length }} 条目录调整后的孤立 OneNote 绑定（原手写笔记已保留）</strong>
        <div
          v-for="d in lib.currentBookDetail.detached_bindings"
          :key="d.block_uid || d.block_id"
          class="detached-row"
        >
          <span>
            原 [{{ d.block_id }}] {{ d.title }}
            <template v-if="d.covered_by_block_id"> → 当前已并入 [{{ d.covered_by_block_id }}]</template>
          </span>
          <button
            type="button"
            class="mini-btn"
            :disabled="lib.busy"
            @click="lib.unbindBlock(d.book_key, d.block_uid || '', d.block_uid || d.block_id)"
          >
            解绑（保留 .one）
          </button>
        </div>
      </div>

      <div class="book-blocks-list">
        <div
          v-for="b in lib.currentBookDetail.blocks"
          :key="b.block_uid"
          class="block-row"
          :aria-current="lib.selected?.book_key===lib.currentBookDetail.book_key && lib.selected?.block_uid===b.block_uid?'location':undefined"
          :class="{
            active: lib.selected?.book_key === lib.currentBookDetail.book_key && lib.selected?.block_uid === b.block_uid,
          }"
          @click="lib.selectBlock(fromVirtualBlock(b, lib.currentBookDetail.book_key, lib.currentBookDetail.title));emit('picked')"
        >
          <div class="block-row-main">
            <div class="block-title-line">
              <span class="block-id">{{ b.block_id }}</span>
              <span class="block-title">{{ b.title }}</span>
              <span class="block-pages">p{{ b.printed_start }}–{{ b.printed_end }} · {{ b.page_count }}页</span>
            </div>
            <div class="block-badges">
              <span v-if="b.toc_path.length > 1" class="tag muted">{{ b.toc_path.join(' / ') }}</span>
              <span v-if="b.has_start_mask || b.has_end_mask" class="badge-mask">已应用边界遮罩</span>
              <span v-if="b.binding" class="badge-onenote">OneNote 已绑</span>
            </div>
          </div>
          <div class="block-row-actions" @click.stop>
            <button
              type="button"
              class="mini-btn"
              :class="{ active: lib.inBasket(lib.currentBookDetail.book_key, b.block_uid) }"
              @click="
                lib.inBasket(lib.currentBookDetail.book_key, b.block_uid)
                  ? lib.removeFromBasket(lib.currentBookDetail.book_key, b.block_uid)
                  : lib.addToBasket(toBasketItem(fromVirtualBlock(b, lib.currentBookDetail.book_key, lib.currentBookDetail.title)))
              "
            >
              {{ lib.inBasket(lib.currentBookDetail.book_key, b.block_uid) ? '✓ 在篮中' : '+ 备课篮' }}
            </button>
            <button
              type="button"
              class="mini-btn"
              :disabled="lib.busy"
              @click="lib.bindOrOpenSelected(fromVirtualBlock(b, lib.currentBookDetail.book_key, lib.currentBookDetail.title))"
            >
              {{ b.binding ? '打开笔记' : 'OneNote' }}
            </button>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
