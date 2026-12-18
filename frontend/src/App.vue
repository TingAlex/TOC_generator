<script setup lang="ts">
import { onMounted, onUnmounted, provide } from 'vue'
import { createWorkbench, workbenchKey } from './composables/workbench'
import SidebarBooks from './components/SidebarBooks.vue'
import HeaderBar from './components/HeaderBar.vue'
import PlanView from './components/plan/PlanView.vue'
import MaskView from './components/mask/MaskView.vue'
import LibraryView from './components/library/LibraryView.vue'
import AdjacentModal from './components/modals/AdjacentModal.vue'
import ShortcutHelpModal from './components/modals/ShortcutHelpModal.vue'

const app = createWorkbench()
provide(workbenchKey, app)

function dismiss(e: MouseEvent) {
  if (e.target instanceof Element && !e.target.closest('#shortcutHelp,#helpToggle'))
    app.mask.help = false
}

onMounted(() => {
  document.addEventListener('keydown', app.key)
  document.addEventListener('click', dismiss)
  window.addEventListener('beforeunload', app.unload)
  void app.init()
})

onUnmounted(() => {
  document.removeEventListener('keydown', app.key)
  document.removeEventListener('click', dismiss)
  window.removeEventListener('beforeunload', app.unload)
})
</script>
<template>
  <SidebarBooks />
  <main :inert="app.busy">
    <HeaderBar />
    <PlanView v-if="app.view === 'plan'" />
    <LibraryView v-else-if="app.view === 'library'" />
    <MaskView v-else />
  </main>
  <Teleport to="body">
    <div id="empty" v-if="!app.busy && app.view === 'mask' && !app.mask.page">
      {{
        app.books.active
          ? '本书无共享边界页，可切换「① 目录规划」查看/调整拆分，或直接点右下角「本书完成」'
          : '没有可审核的边界页'
      }}
    </div>
    <ShortcutHelpModal v-if="app.mask.help" />
    <AdjacentModal v-if="app.mask.adjacent" />
  </Teleport>
</template>
