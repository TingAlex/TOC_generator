<script setup lang="ts">
import { useWorkbench } from '../../composables/workbench'
import LibraryToolbar from './LibraryToolbar.vue'
import ShelfResults from './ShelfResults.vue'
import BookBlocksPane from './BookBlocksPane.vue'
import BindingsPane from './BindingsPane.vue'
import BlockInspector from './BlockInspector.vue'

const { library: lib, books } = useWorkbench()

function toggleInspectorBasket() {
  lib.inspectorTab = lib.inspectorTab === 'basket' ? 'detail' : 'basket'
}
</script>
<template>
  <div id="libraryView">
    <LibraryToolbar />
    <div id="libraryWorkspace">
      <div id="libraryMainPane">
        <ShelfResults v-if="lib.subView === 'search'" />
        <BookBlocksPane v-else-if="lib.subView === 'book'" />
        <BindingsPane v-else />
      </div>
      <BlockInspector />
    </div>
    <footer id="libraryFooter" :title="books.dataDir ? '数据目录：' + books.dataDir : ''">
      <span id="libraryStatus" role="status" :class="{ warning: lib.warning }">
        {{ lib.message }}
      </span>
      <span v-if="lib.fallbackPdfPath" class="fallback-path" :title="lib.fallbackPdfPath">
        PDF 路径：{{ lib.fallbackPdfPath }}
      </span>
      <button id="libraryBasketToggle" @click="toggleInspectorBasket">
        {{ lib.inspectorTab === 'basket' ? '返回块预览' : `备课篮 (${lib.basket.length})` }}
      </button>
    </footer>
  </div>
</template>
