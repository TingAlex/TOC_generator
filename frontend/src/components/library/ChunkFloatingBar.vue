<script setup lang="ts">
import { ref, watch } from 'vue'
import { ALL_CHUNK_TYPES, CHUNK_TYPE_META, QUICK_CHUNK_TYPES, type FloatingBarCoords } from '../../lib/chunkBoxGeometry'
import type { LogicalChunkItem, LogicalChunkType } from '../../lib/libraryTypes'

const props = defineProps<{
  visible: boolean
  coords: FloatingBarCoords | null
  selectedAtomCount: number
  selectedChunks: LogicalChunkItem[]
  activeRegionIdx: number
  drawMode: 'none' | 'new-chunk' | 'add-region'
}>()

const emit = defineEmits<{
  'create-from-atoms': [chunkType: LogicalChunkType]
  'append-to-chunk': []
  'clear-atoms': []
  'update-chunk-type': [chunkId: string, chunkType: LogicalChunkType]
  'confirm-chunk': [chunkId: string]
  'toggle-add-region': []
  'delete-region': [chunkId: string, regionIdx: number]
  'delete-chunk': [chunkId: string]
  'merge-selected': []
  'clear-chunks': []
}>()

const openMenu = ref<'atom-types' | 'chunk-types' | 'more' | null>(null)

watch(
  () => [props.visible, props.selectedAtomCount, props.selectedChunks.length],
  () => {
    openMenu.value = null
  },
)
</script>

<template>
  <div
    v-if="visible && coords"
    class="book-floating-bar"
    :class="`placement-${coords.placement}`"
    :style="{ left: `${coords.left}px`, top: `${coords.top}px` }"
    data-role="chunk-floating-bar"
    @pointerdown.stop
    @click.stop
  >
    <!-- Mode A: OCR Atoms Selected -->
    <template v-if="selectedAtomCount > 0">
      <span class="book-floating-count">已选 {{ selectedAtomCount }} 原子</span>

      <div class="book-floating-split-btn">
        <button
          type="button"
          class="mini-btn active"
          data-role="btn-create-chunk"
          @click="emit('create-from-atoms', 'worked_example')"
        >
          ✓ 组为新块
        </button>
        <button
          type="button"
          class="mini-btn active book-floating-caret"
          title="选择类型并组合"
          @click="openMenu = openMenu === 'atom-types' ? null : 'atom-types'"
        >
          ▾
        </button>
        <div v-if="openMenu === 'atom-types'" class="book-floating-popover">
          <button
            v-for="t in QUICK_CHUNK_TYPES"
            :key="t"
            type="button"
            class="book-floating-pop-item"
            @click="emit('create-from-atoms', t); openMenu = null"
          >
            <span class="book-floating-dot" :style="{ background: CHUNK_TYPE_META[t].color }" />
            标为「{{ CHUNK_TYPE_META[t].label }}」
          </button>
        </div>
      </div>

      <button
        v-if="selectedChunks.length === 1"
        type="button"
        class="mini-btn"
        title="将选中原子并入当前选中的逻辑组块"
        @click="emit('append-to-chunk')"
      >
        + 并入当前块
      </button>

      <button
        type="button"
        class="mini-btn"
        @click="emit('create-from-atoms', 'noise')"
      >
        🗑 归噪点
      </button>

      <button
        type="button"
        class="mini-btn book-floating-close"
        title="清空原子选择 (Esc)"
        @click="emit('clear-atoms')"
      >
        ✕
      </button>
    </template>

    <!-- Mode B: 1 Logical Chunk Selected -->
    <template v-else-if="selectedChunks.length === 1">
      <span class="book-floating-count">
        {{ (selectedChunks[0].label || selectedChunks[0].title || CHUNK_TYPE_META[selectedChunks[0].chunk_type].label).slice(0, 14) }}
      </span>

      <div class="book-floating-split-btn">
        <button
          type="button"
          class="mini-btn"
          data-role="btn-chunk-type-menu"
          @click="openMenu = openMenu === 'chunk-types' ? null : 'chunk-types'"
        >
          {{ CHUNK_TYPE_META[selectedChunks[0].chunk_type]?.label || selectedChunks[0].chunk_type }} ▾
        </button>
        <div v-if="openMenu === 'chunk-types'" class="book-floating-popover">
          <button
            v-for="t in ALL_CHUNK_TYPES"
            :key="t"
            type="button"
            class="book-floating-pop-item"
            @click="emit('update-chunk-type', selectedChunks[0].chunk_id, t); openMenu = null"
          >
            <span class="book-floating-dot" :style="{ background: CHUNK_TYPE_META[t].color }" />
            改为「{{ CHUNK_TYPE_META[t].label }}」
          </button>
        </div>
      </div>

      <button
        type="button"
        class="mini-btn qa-btn-confirm"
        @click="emit('confirm-chunk', selectedChunks[0].chunk_id)"
      >
        ✓ 确认
      </button>

      <button
        type="button"
        class="mini-btn"
        :class="{ active: drawMode === 'add-region' }"
        title="在 PDF 上拖拽框选为当前组块补画新区域"
        @click="emit('toggle-add-region')"
      >
        {{ drawMode === 'add-region' ? '取消补框' : '+ 补画框' }}
      </button>

      <div class="book-floating-more-wrap">
        <button
          type="button"
          class="mini-btn"
          title="更多操作"
          @click="openMenu = openMenu === 'more' ? null : 'more'"
        >
          ⋯
        </button>
        <div v-if="openMenu === 'more'" class="book-floating-popover right-aligned">
          <button
            type="button"
            class="book-floating-pop-item danger"
            @click="emit('delete-region', selectedChunks[0].chunk_id, activeRegionIdx); openMenu = null"
          >
            ✂ 删除当前这个框
          </button>
          <button
            type="button"
            class="book-floating-pop-item danger"
            @click="emit('delete-chunk', selectedChunks[0].chunk_id); openMenu = null"
          >
            🗑 删除整个组块
          </button>
        </div>
      </div>

      <button
        type="button"
        class="mini-btn book-floating-close"
        title="取消选中 (Esc)"
        @click="emit('clear-chunks')"
      >
        ✕
      </button>
    </template>

    <!-- Mode C: Multiple Logical Chunks Selected -->
    <template v-else-if="selectedChunks.length >= 2">
      <span class="book-floating-count">已选 {{ selectedChunks.length }} 块</span>
      <button
        type="button"
        class="mini-btn active"
        data-role="btn-merge-chunks"
        @click="emit('merge-selected')"
      >
        🔗 合并为单块
      </button>
      <button
        type="button"
        class="mini-btn book-floating-close"
        title="取消选中 (Esc)"
        @click="emit('clear-chunks')"
      >
        ✕
      </button>
    </template>
  </div>
</template>
